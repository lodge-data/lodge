"""Original tenant configuration capabilities remain independent of marking authority."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.modules.permissions.data_access import marking_operator as operator
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as, _setup


def test_configuration_capabilities_remain_separate_from_key_authority(
    engine, owner_engine, access_fixture
):
    from backend.models.access.role_definitions import RoleDefinition
    from backend.models.access.tenant_role_grants import TenantRoleGrant

    f = access_fixture
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        role = RoleDefinition(
            tenant_id=f.tenant,
            scope="tenant",
            key=f"marking-{uuid.uuid4().hex}",
            name="Marking vocabulary editor",
            capabilities=["marking.vocabulary.write"],
        )
        session.add(role)
        session.flush()
        role_id = role.id
        session.add(TenantRoleGrant(tenant_id=f.tenant, user_id=actor, role_id=role_id))
        session.commit()
    with _as(engine, f) as session:
        projects = operator.list_marking_projects(session, actor, tenant_id=f.tenant)
        assert {"id": str(f.project), "name": "Access isolation probe"} in projects["projects"]
        marking = operator.create_marking(
            session,
            f.project,
            actor,
            value="confidential",
            name="Confidential",
            sealed=True,
            default_operations=["export", "agent"],
        )
        key = uuid.UUID(marking["id"])
        assert marking["sealed"] and set(marking["default_operations"]) == {"export", "agent"}
        assert not any(marking["caller"].values())
        assert operator.list_operated_markings(session, actor, tenant_id=f.tenant)["total"] == 0
        session.commit()
    with _as(engine, f) as session, pytest.raises(DBAPIError, match="capability"):
        operator.list_marking_vocabulary(session, f.project, actor)
    with _as(engine, f) as session, pytest.raises(DBAPIError, match="capability"):
        operator.set_marking_authority(
            session, f.project, key, actor, holder_kind="user", holder_id=actor, may_assign=True
        )
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE role_definitions SET capabilities=CAST(:caps AS jsonb) WHERE id=:id"),
            {
                "id": role_id,
                "caps": (
                    '["marking.vocabulary.write","marking.vocabulary.read",'
                    '"marking.authority.manage"]'
                ),
            },
        )
        session.commit()
    with _as(engine, f) as session:
        assert operator.list_marking_vocabulary(session, f.project, actor)["total"] == 2
        appointment = operator.set_marking_authority(
            session, f.project, key, actor, holder_kind="user", holder_id=actor, may_assign=True
        )
        assert operator.list_marking_authorities(session, f.project, key, actor)["total"] == 1
        people = operator.list_marking_principals(
            session, f.project, key, actor, holder_kind="user", query="Access reader"
        )
        assert [row["id"] for row in people["items"]] == [str(actor)]
        assert (
            operator.rename_marking(session, f.project, key, actor, name="Reviewed confidential")[
                "name"
            ]
            == "Reviewed confidential"
        )
        changed = operator.update_marking(
            session,
            f.project,
            key,
            actor,
            name="Reviewed confidential",
            default_operations=["aggregate"],
        )
        assert changed["default_operations"] == ["aggregate"] and changed["sealed"]
        assert operator.remove_marking_authority(session, f.project, key, actor, appointment)
        assert operator.delete_marking(session, f.project, key, actor)
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_rules WHERE project_id=:p"), {"p": f.project}
            )
            == 0
        )
        session.commit()


def test_private_operator_ledgers_are_not_runtime_accessible(engine, owner_engine, access_fixture):
    f = access_fixture
    _setup(owner_engine, f)
    for relation in ("steward_markings", "marking_operator_audit"):
        with _as(engine, f) as session, pytest.raises(DBAPIError, match="permission denied"):
            session.execute(text(f"SELECT * FROM lodge_private.{relation}"))


def _authority_manager(owner_engine, f) -> uuid.UUID:
    from backend.models.access.role_definitions import RoleDefinition
    from backend.models.access.tenant_role_grants import TenantRoleGrant

    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        role = RoleDefinition(
            tenant_id=f.tenant,
            scope="tenant",
            key=f"marking-authority-{uuid.uuid4().hex}",
            name="Marking authority manager",
            capabilities=["marking.authority.manage", "marking.vocabulary.write"],
        )
        session.add(role)
        session.flush()
        session.add(TenantRoleGrant(tenant_id=f.tenant, user_id=actor, role_id=role.id))
        session.commit()
    return actor


def _operator_marking(engine, f, actor) -> uuid.UUID:
    with _as(engine, f) as session:
        marking = operator.create_marking(
            session, f.project, actor, value=f"m{uuid.uuid4().hex[:12]}", name="Contract terms"
        )
        session.commit()
    return uuid.UUID(marking["id"])


def test_authority_manager_cannot_take_over_an_in_use_marking(engine, owner_engine, access_fixture):
    from backend.models.access.users import User
    from backend.modules.permissions.data_access.store import intern_requirements
    from backend.modules.permissions.data_access.tuples import AccessRequirements

    f = access_fixture
    actor = _authority_manager(owner_engine, f)
    in_use = _operator_marking(engine, f, actor)
    stewarded = _operator_marking(engine, f, actor)
    with Session(owner_engine) as session:
        intern_requirements(session, f.project, AccessRequirements(markings=frozenset({in_use})))
        steward = User(
            tenant_id=f.tenant,
            email=f"steward-{uuid.uuid4().hex}@example.test",
            display_name="Marking steward",
        )
        session.add(steward)
        session.flush()
        steward_id = steward.id
        steward_authority = session.scalar(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,key_id,"
                "holder_kind,holder_id,may_grant,may_assign,may_remove) SELECT tenant_id,"
                "project_id,dimension_id,id,'user',:holder,true,true,true FROM access_keys "
                "WHERE id=:key RETURNING id"
            ),
            {"holder": steward_id, "key": stewarded},
        )
        session.commit()
    try:
        for key in (in_use, stewarded):
            with _as(engine, f) as session, pytest.raises(DBAPIError, match="marking authority"):
                operator.set_marking_authority(
                    session,
                    f.project,
                    key,
                    actor,
                    holder_kind="user",
                    holder_id=actor,
                    may_grant=True,
                    may_assign=True,
                    may_remove=True,
                )
        with _as(engine, f) as session, pytest.raises(DBAPIError, match="marking authority"):
            operator.remove_marking_authority(
                session, f.project, stewarded, actor, steward_authority
            )
        with _as(engine, f) as session:
            # An unused marking with no operator can still receive its first operator.
            fresh = _operator_marking(engine, f, actor)
            appointment = operator.set_marking_authority(
                session,
                f.project,
                fresh,
                actor,
                holder_kind="user",
                holder_id=actor,
                may_grant=True,
            )
            session.commit()
        with _as(engine, f) as session:
            # Holding only GRANT does not let the operator add ASSIGN or REMOVE.
            with pytest.raises(DBAPIError, match="marking authority"):
                operator.set_marking_authority(
                    session,
                    f.project,
                    fresh,
                    actor,
                    holder_kind="user",
                    holder_id=actor,
                    may_grant=True,
                    may_remove=True,
                )
        with _as(engine, f) as session:
            assert operator.remove_marking_authority(session, f.project, fresh, actor, appointment)
            session.commit()
        with Session(owner_engine) as session:
            holders = session.execute(
                text(
                    "SELECT key_id,holder_id FROM access_key_authorities "
                    "WHERE project_id=:p ORDER BY key_id"
                ),
                {"p": f.project},
            ).all()
        assert [tuple(row) for row in holders] == [(stewarded, steward_id)]
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM access_key_authorities WHERE project_id=:p"), {"p": f.project}
            )
            connection.execute(text("DELETE FROM users WHERE id=:u"), {"u": steward_id})
