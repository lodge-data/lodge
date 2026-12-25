"""Actual sticky projections and authenticated, revocable dual-control removal."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.sealed_removal import (
    approve_sealed_removal,
    list_sealed_requirements,
    run_sealed_removal,
    withdraw_sealed_removal_approval,
)
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.support.data_access import access_fixture as access_fixture


def _prepare(owner, f, operation="read", property_name="", *, target=None):
    key, source = uuid.uuid4(), uuid.uuid4()
    with Session(owner) as session:
        second = User(
            tenant_id=f.tenant,
            email=f"seal-{uuid.uuid4()}@example.test",
            display_name="Second steward",
        )
        entity = (
            None
            if target is not None
            else Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="record",
                canonical_name="Sealed record",
                properties={"secret": "Complete protected value"},
            )
        )
        session.add(second)
        if entity is not None:
            session.add(entity)
        session.flush()
        kind, entity_id = target if target is not None else ("entity", entity.id)
        second_id = second.id
        session.execute(
            text(
                "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name,sealed) "
                "SELECT :k,:t,:p,dimension_id,:value,'Sealed',true FROM access_keys WHERE id=:old"
            ),
            {
                "k": key,
                "t": f.tenant,
                "p": f.project,
                "kind": kind,
                "value": f"sealed_{key.hex}",
                "old": f.marking,
            },
        )
        for actor in (uuid.UUID(f.principal.principal_id), second_id):
            session.execute(
                text(
                    "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,key_id,"
                    "holder_kind,holder_id,may_remove) SELECT :t,:p,dimension_id,:k,'user',:u,true "
                    "FROM access_keys WHERE id=:k"
                ),
                {"t": f.tenant, "p": f.project, "kind": kind, "k": key, "u": actor},
            )
        requirement = intern_requirements(
            session, f.project, AccessRequirements(markings=frozenset({key}))
        )
        if operation != "read":
            session.execute(
                text(
                    "INSERT INTO "
                    "lodge_private.operation_rule_contributions(project_id,target_kind,target_id,"
                    "operation,property_name,source_kind,source_id,tuple_id) "
                    "VALUES(:p,:kind,:id,:op,:property,'rule',:source,:tuple)"
                ),
                {
                    "p": f.project,
                    "kind": kind,
                    "id": entity_id,
                    "op": operation,
                    "property": property_name,
                    "source": source,
                    "tuple": requirement,
                },
            )
        elif property_name:
            session.execute(
                text(
                    "INSERT INTO "
                    "lodge_private.property_rule_contributions(project_id,target_kind,target_id,"
                    "property_name,rule_id,tuple_id) "
                    "VALUES(:p,:kind,:id,:property,:source,:tuple)"
                ),
                {
                    "p": f.project,
                    "kind": kind,
                    "id": entity_id,
                    "property": property_name,
                    "source": source,
                    "tuple": requirement,
                },
            )
            session.execute(
                text("SELECT lodge_private.refresh_property_projection(:p,:kind,:id)"),
                {"p": f.project, "kind": kind, "id": entity_id},
            )
        else:
            session.execute(
                text(
                    "SELECT lodge_set_access_contributions(:p,'rule',:source,"
                    "jsonb_build_array(jsonb_build_object('target_kind',CAST(:kind AS text),"
                    "'target_id',CAST(:id AS uuid),'tuple_id',CAST(:tuple AS uuid))))"
                ),
                {
                    "p": f.project,
                    "kind": kind,
                    "id": entity_id,
                    "source": source,
                    "tuple": requirement,
                },
            )
        session.commit()
    return entity_id, key, source, AccessPrincipal("user", str(second_id))


def _floor(engine, f, principal=None):
    with (
        tenant_scope(f.tenant),
        principal_scope(principal or f.principal),
        Session(engine) as session,
    ):
        return list_sealed_requirements(session, f.project)["items"][0]


def _approve(engine, f, floor, principal=None):
    principal = principal or f.principal
    with tenant_scope(f.tenant), principal_scope(principal), Session(engine) as session:
        result = approve_sealed_removal(
            session,
            f.project,
            uuid.UUID(principal.principal_id),
            uuid.UUID(floor["id"]),
            floor["version"],
            floor["evidence_digest"],
            "Reviewed complete current source",
        )
        session.commit()
        return result


def _withdraw_source(owner, f, source, *, kind="entity"):
    with Session(owner) as session:
        targets = (
            session.execute(
                text(
                    "SELECT target_id FROM access_requirement_contributions WHERE "
                    "project_id=:p AND source_id=:s"
                ),
                {"p": f.project, "s": source},
            )
            .scalars()
            .all()
        )
        session.execute(
            text("SELECT lodge_replace_access_contributions(:p,'rule',:source,'[]')"),
            {"p": f.project, "source": source},
        )
        properties = (
            session.execute(
                text(
                    "DELETE FROM lodge_private.property_rule_contributions WHERE project_id=:p "
                    "AND rule_id=:source RETURNING target_id"
                ),
                {"p": f.project, "source": source},
            )
            .scalars()
            .all()
        )
        session.execute(
            text(
                "DELETE FROM lodge_private.operation_rule_contributions WHERE project_id=:p "
                "AND source_id=:source"
            ),
            {"p": f.project, "source": source},
        )
        for target in set(targets + properties):
            session.execute(
                text("SELECT lodge_private.refresh_property_projection(:p,:kind,:id)"),
                {"p": f.project, "id": target, "kind": kind},
            )
        session.commit()


def _claim(owner, identifier):
    with Session(owner) as session:
        session.execute(
            text(
                "UPDATE access_work SET "
                "status='running',attempts=attempts+1,lease_until=now()+interval '5 minutes' "
                "WHERE id=:id"
            ),
            {"id": identifier},
        )
        item = work.WorkItem(
            *session.execute(
                text(f"SELECT {work._ITEM_COLUMNS} FROM access_work WHERE id=:id"),
                {"id": identifier},
            ).one()
        )
        session.commit()
        return item


@pytest.mark.parametrize(
    "operation,property_name",
    [
        ("read", ""),
        ("read", "secret"),
        ("write", ""),
        ("export", "secret"),
        ("embed", ""),
        ("agent", ""),
        ("aggregate", ""),
    ],
)
@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
def test_rule_withdrawal_keeps_seal_until_two_authenticated_people_publish(
    engine, owner_engine, access_fixture, operation, property_name
):
    f = access_fixture
    entity, key, source, second = _prepare(owner_engine, f, operation, property_name)
    _withdraw_source(owner_engine, f, source)
    floor = _floor(engine, f)
    assert floor["operation"] == operation and floor["property_name"] == property_name
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        row = session.get(Entity, entity)
        if operation == "read" and not property_name:
            assert row is None, "Withdrawing the rule must not disclose the sealed root"
        elif operation == "read":
            assert row is not None and "secret" not in row.properties
        else:
            assert session.execute(
                text(
                    "SELECT * FROM lodge_denied_access_operations(:p,'entity',"
                    "ARRAY[CAST(:id AS uuid)],:op)"
                ),
                {"p": f.project, "id": entity, "op": operation},
            ).all()
    assert _approve(engine, f, floor)["status"] == "pending"
    assert _approve(engine, f, floor)["approval_count"] == 1
    result = _approve(engine, f, floor, second)
    assert result["status"] == "queued" and result["work_id"]
    with Session(owner_engine) as session:
        assert session.scalar(
            text("SELECT removed_at IS NULL FROM lodge_private.sealed_requirements WHERE id=:id"),
            {"id": uuid.UUID(floor["id"])},
        )
    drain(lambda: Session(owner_engine), max_batches=2)
    with Session(owner_engine) as session:
        job = work.get_job(session, f.project, uuid.UUID(result["work_id"]))
        assert job["status"] == "succeeded", job
        assert job["result"]["removed"]
        assert session.scalar(
            text(
                "SELECT removed_at IS NOT NULL FROM lodge_private.sealed_requirements WHERE id=:id"
            ),
            {"id": uuid.UUID(floor["id"])},
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.sealed_removal_approvals WHERE floor_id=:id"
                ),
                {"id": uuid.UUID(floor["id"])},
            )
            == 2
        )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        row = session.get(Entity, entity)
        assert row is not None and row.properties["secret"] == "Complete protected value"
        assert not session.execute(
            text(
                "SELECT * FROM lodge_denied_access_operations(:p,'entity',ARRAY[CAST(:id AS "
                "uuid)],:op)"
            ),
            {"p": f.project, "id": entity, "op": operation},
        ).all()


@pytest.mark.parametrize("change", ["content", "authority", "withdraw", "cancel", "stale_lease"])
def test_queued_removal_refuses_changed_evidence_or_controls(
    engine, owner_engine, access_fixture, change
):
    f = access_fixture
    entity, key, source, second = _prepare(owner_engine, f)
    _withdraw_source(owner_engine, f, source)
    floor = _floor(engine, f)
    _approve(engine, f, floor)
    result = _approve(engine, f, floor, second)
    identifier = uuid.UUID(result["work_id"])
    item = _claim(owner_engine, identifier)
    if change == "withdraw":
        approval = next(
            a["approval_id"] for a in result["approvals"] if a["actor_id"] == second.principal_id
        )
        with tenant_scope(f.tenant), principal_scope(second), Session(engine) as session:
            assert withdraw_sealed_removal_approval(
                session,
                f.project,
                uuid.UUID(second.principal_id),
                uuid.UUID(floor["id"]),
                uuid.UUID(approval),
            )
            session.commit()
    else:
        with Session(owner_engine) as session:
            if change == "content":
                session.execute(
                    text(
                        "UPDATE entities SET canonical_name='Changed after approval' WHERE id=:id"
                    ),
                    {"id": entity},
                )
            elif change == "authority":
                session.execute(
                    text("DELETE FROM access_key_authorities WHERE key_id=:k AND holder_id=:actor"),
                    {"k": key, "actor": uuid.UUID(second.principal_id)},
                )
            elif change == "cancel":
                assert work.cancel(session, f.project, identifier)
            else:
                session.execute(
                    text("UPDATE access_work SET attempts=attempts+1 WHERE id=:id"),
                    {"id": identifier},
                )
            session.commit()
    with Session(owner_engine) as session:
        with pytest.raises((DBAPIError, RuntimeError, ValueError)):
            run_sealed_removal(session, item, lambda: Session(owner_engine))
        session.rollback()
        assert session.scalar(
            text("SELECT removed_at IS NULL FROM lodge_private.sealed_requirements WHERE id=:id"),
            {"id": uuid.UUID(floor["id"])},
        )


def test_runtime_cannot_forge_a_second_person_or_read_private_seal_ledger(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    _, _, _, second = _prepare(owner_engine, f)
    floor = _floor(engine, f)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(PermissionError, match="authenticated person"):
            approve_sealed_removal(
                session,
                f.project,
                uuid.UUID(second.principal_id),
                uuid.UUID(floor["id"]),
                floor["version"],
                floor["evidence_digest"],
                "Forged second person",
            )
        with pytest.raises(DBAPIError):
            session.execute(text("SELECT * FROM lodge_private.sealed_removal_approvals"))
        session.rollback()
        with pytest.raises(DBAPIError):
            session.execute(
                text("SELECT lodge_approve_sealed_removal(:p,:id,:version,:digest,'Unsigned')"),
                {
                    "p": f.project,
                    "id": uuid.UUID(floor["id"]),
                    "version": floor["version"],
                    "digest": floor["evidence_digest"],
                },
            )
        session.rollback()
