"""Actual runtime-role marking operators cannot enumerate unrelated policy metadata."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access import marking_operator as operator
from backend.modules.permissions.data_access.governance_worker import drain
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as, _count, _setup


@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
def test_operator_scoped_assignment_never_issues_policy_read(engine, owner_engine, access_fixture):
    f = access_fixture
    entity = _setup(owner_engine, f, flags=("assign", "remove"))
    actor = uuid.UUID(f.principal.principal_id)
    with _as(engine, f) as session:
        page = operator.list_operated_markings(session, actor, tenant_id=f.tenant)
        assert page["total"] == 1 and page["markings"][0]["id"] == str(f.marking)
        assert page["markings"][0]["caller"] == {
            "may_grant": False,
            "may_assign": True,
            "may_remove": True,
        }
        assigned = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=entity,
            operations=["export"],
        )
        assert assigned["operations"] == ["export"]
        # A scoped receiver grants no direct access to the vocabulary or rules.
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_keys WHERE project_id=:p"), {"p": f.project}
            )
            == 0
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_rules WHERE project_id=:p"), {"p": f.project}
            )
            == 0
        )
        assert (
            session.scalar(
                text("SELECT lodge_access_admin_write_allowed(:p,'read',CAST(:p AS text))"),
                {"p": f.project},
            )
            is False
        )
        assert "Confidential source title" not in str(
            operator.list_marking_assignments(session, f.project, f.marking, actor)
        )
        session.commit()
    assert _count(engine, f, entity) == 1, "Export-only marking must preserve ordinary reads"
    with _as(engine, f) as session:
        assert session.execute(
            text(
                "SELECT * FROM lodge_denied_access_operations(:p,'entity',"
                "ARRAY[CAST(:id AS uuid)],'export')"
            ),
            {"p": f.project, "id": entity},
        ).all()
        removed = operator.remove_marking_assignment(
            session, f.project, uuid.UUID(assigned["id"]), actor, key_id=f.marking
        )
        assert removed == {"removed": True, "sealed_floor_ids": []}
        session.commit()
    with _as(engine, f) as session:
        assert not session.execute(
            text(
                "SELECT * FROM lodge_denied_access_operations(:p,'entity',"
                "ARRAY[CAST(:id AS uuid)],'export')"
            ),
            {"p": f.project, "id": entity},
        ).all()


def test_assign_only_cannot_remove_or_narrow_or_enumerate_clearances(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    entity = _setup(owner_engine, f, flags=("assign",))
    actor = uuid.UUID(f.principal.principal_id)
    with _as(engine, f) as session:
        first = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=entity,
            operations=["export"],
        )
        second = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=entity,
            operations=["agent"],
        )
        assert second["id"] == first["id"] and set(second["operations"]) == {"export", "agent"}
        session.commit()
    for action in (
        lambda s: operator.remove_marking_assignment(
            s, f.project, uuid.UUID(first["id"]), actor, key_id=f.marking
        ),
        lambda s: operator.list_marking_clearances(s, f.project, f.marking, actor),
    ):
        with _as(engine, f) as session, pytest.raises(DBAPIError, match="authority"):
            action(session)
    with Session(owner_engine) as session:
        session.execute(
            text("DELETE FROM access_key_authorities WHERE project_id=:p"), {"p": f.project}
        )
        session.commit()
    with _as(engine, f) as session:
        assert operator.list_operated_markings(session, actor, tenant_id=f.tenant)["total"] == 0
        with pytest.raises(DBAPIError, match="authority"):
            operator.assign_marking(
                session, f.project, f.marking, actor, target_kind="entity", target_id=entity
            )


@pytest.mark.parametrize("property_name", [None, "secret"])
def test_manual_marking_independent_sources_and_protected_values(
    engine, owner_engine, access_fixture, property_name
):
    f = access_fixture
    entity = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    with _as(engine, f) as session:
        assigned = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=entity,
            property_name=property_name,
            operations=["read"],
        )
        session.commit()
    with _as(engine, f) as session:
        row = session.get(Entity, entity)
        if property_name:
            assert row is not None and "secret" not in row.properties
            assert not session.execute(
                text("SELECT value FROM entity_restricted_properties WHERE entity_id=:id"),
                {"id": entity},
            ).all()
        else:
            assert row is None
        assert operator.list_marking_assignments(session, f.project, f.marking, actor)["total"] == 1
        operator.remove_marking_assignment(
            session, f.project, uuid.UUID(assigned["id"]), actor, key_id=f.marking
        )
        session.commit()
    with _as(engine, f) as session:
        assert session.get(Entity, entity).properties["secret"] == "Complete protected field"


def test_foreign_key_target_and_actor_forgery_refused(engine, owner_engine, access_fixture):
    f = access_fixture
    entity = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    with _as(engine, f) as session, pytest.raises(DBAPIError, match="unavailable"):
        operator.assign_marking(
            session, f.project, uuid.uuid4(), actor, target_kind="entity", target_id=entity
        )
    with _as(engine, f) as session, pytest.raises(DBAPIError, match="unavailable"):
        operator.assign_marking(
            session, f.project, f.marking, actor, target_kind="entity", target_id=uuid.uuid4()
        )
    with _as(engine, f) as session, pytest.raises(PermissionError, match="authenticated"):
        operator.assign_marking(
            session, f.project, f.marking, uuid.uuid4(), target_kind="entity", target_id=entity
        )
    with _as(engine, f) as session, pytest.raises(DBAPIError, match="Invalid verified"):
        session.execute(
            text("SELECT lodge_operate_marking(:payload,:signature)"),
            {"payload": "{}", "signature": "0" * 64},
        )


def test_signed_command_cannot_replay_or_change_key(engine, owner_engine, access_fixture):
    f = access_fixture
    _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    with _as(engine, f) as session:
        transaction = session.scalar(text("SELECT pg_current_xact_id()::text"))
        payload, signature = sign_auth_assertion(
            "lodge-db:marking-operator",
            {
                "actor": str(actor),
                "tenant": str(f.tenant) if f.tenant else None,
                "project": str(f.project),
                "key": str(f.marking),
                "action": "assignments",
                "arguments": {},
                "transaction": transaction,
            },
        )
        assert (
            session.scalar(
                text("SELECT lodge_operate_marking(:p,:s)"), {"p": payload, "s": signature}
            )["total"]
            == 0
        )
        session.commit()
    for changed in (payload, payload.replace(str(f.marking), str(uuid.uuid4()))):
        with _as(engine, f) as session, pytest.raises(DBAPIError, match="Invalid verified"):
            session.execute(
                text("SELECT lodge_operate_marking(:p,:s)"), {"p": changed, "s": signature}
            )


def test_clearance_queues_cancellable_work_and_revokes_only_own_rule(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    entity = _setup(owner_engine, f, hidden=True)
    actor = uuid.UUID(f.principal.principal_id)
    assert _count(engine, f, entity) == 0
    with _as(engine, f) as session:
        result = operator.set_marking_clearance(
            session,
            f.project,
            f.marking,
            actor,
            holder_kind="user",
            holder_id=actor,
            enabled=True,
            justification="Current operator decision",
        )
        assert result["work_id"]
        job = operator.get_marking_job(
            session, f.project, f.marking, actor, uuid.UUID(result["work_id"])
        )
        assert job["status"] == "queued"
        assert operator.cancel_marking_job(
            session, f.project, f.marking, actor, uuid.UUID(result["work_id"])
        )
        assert operator.retry_marking_job(
            session, f.project, f.marking, actor, uuid.UUID(result["work_id"])
        )
        session.commit()
    drain(lambda: Session(owner_engine), max_batches=20)
    assert _count(engine, f, entity) == 1
    with _as(engine, f) as session:
        rows = operator.list_marking_clearances(session, f.project, f.marking, actor)
        assert rows["total"] == 1 and rows["items"][0]["managed"]
        operator.set_marking_clearance(
            session,
            f.project,
            f.marking,
            actor,
            holder_kind="user",
            holder_id=actor,
            enabled=False,
            justification="Revoked",
        )
        session.commit()
    assert _count(engine, f, entity) == 0


def test_scope_seal_removal_uses_two_people_and_withdraw_survives_authority_revocation(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    entity = _setup(owner_engine, f, sealed=True)
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        second = User(
            tenant_id=f.tenant,
            email=f"operator-{uuid.uuid4()}@example.test",
            display_name="Independent reviewer",
        )
        session.add(second)
        session.flush()
        second_id = second.id
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,key_id,"
                "holder_kind,holder_id,may_remove) SELECT :t,:p,dimension_id,id,'user',:actor,true "
                "FROM access_keys WHERE id=:key"
            ),
            {"t": f.tenant, "p": f.project, "actor": second_id, "key": f.marking},
        )
        session.commit()
    with _as(engine, f) as session:
        assigned = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=entity,
            operations=["read"],
        )
        removed = operator.remove_marking_assignment(
            session, f.project, uuid.UUID(assigned["id"]), actor, key_id=f.marking
        )
        assert len(removed["sealed_floor_ids"]) == 1
        floor = operator.list_marking_sealed_requirements(session, f.project, f.marking, actor)[
            "items"
        ][0]
        result = operator.approve_marking_sealed_removal(
            session,
            f.project,
            f.marking,
            actor,
            uuid.UUID(floor["id"]),
            floor["version"],
            floor["evidence_digest"],
            "Reviewed complete current source",
        )
        assert result["approval_count"] == 1
        own_approval = uuid.UUID(result["approvals"][0]["approval_id"])
        session.commit()
    with Session(owner_engine) as session:
        session.execute(
            text("DELETE FROM access_key_authorities WHERE holder_id=:actor AND project_id=:p"),
            {"actor": actor, "p": f.project},
        )
        session.commit()
    with _as(engine, f) as session:
        own = operator.list_my_marking_approvals(session, actor, tenant_id=f.tenant)
        assert own["total"] == 1 and own["items"][0]["approval_id"] == str(own_approval)
        assert own["items"][0]["current"] is False
        assert "Sealed" not in str(own) and "Confidential source title" not in str(own)
        assert operator.list_operated_markings(session, actor, tenant_id=f.tenant)["total"] == 0
        assert operator.withdraw_marking_sealed_approval(
            session, f.project, f.marking, actor, uuid.UUID(floor["id"]), own_approval
        )
        assert (
            session.scalar(
                text("SELECT lodge_access_admin_write_allowed(:p,'read',CAST(:p AS text))"),
                {"p": f.project},
            )
            is False
        )
        session.commit()
    assert _count(engine, f, entity) == 0
    # A different person cannot reuse the withdrawn first signature.
    second_principal = AccessPrincipal("user", str(second_id))
    with _as(engine, f, second_principal) as session:
        result = operator.approve_marking_sealed_removal(
            session,
            f.project,
            f.marking,
            second_id,
            uuid.UUID(floor["id"]),
            floor["version"],
            floor["evidence_digest"],
            "Independent current review",
        )
        assert result["approval_count"] == 1 and result["status"] == "pending"
        session.commit()
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,key_id,"
                "holder_kind,holder_id,may_remove) SELECT :t,:p,dimension_id,id,'user',:actor,true "
                "FROM access_keys WHERE id=:key"
            ),
            {"t": f.tenant, "p": f.project, "actor": actor, "key": f.marking},
        )
        session.commit()
    with _as(engine, f) as session:
        result = operator.approve_marking_sealed_removal(
            session,
            f.project,
            f.marking,
            actor,
            uuid.UUID(floor["id"]),
            floor["version"],
            floor["evidence_digest"],
            "Renewed current independent approval",
        )
        assert result["approval_count"] == 2 and result["status"] == "queued"
        session.commit()
    drain(lambda: Session(owner_engine), max_batches=20)
    assert _count(engine, f, entity) == 1
