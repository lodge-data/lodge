"""Non-read restrictions compose using the runtime principal's actual tuple set."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_requirements import (
    PendingOperationRequirements,
    denied_operations,
    required_tuple_ids,
)
from backend.modules.permissions.data_access.rule_store import create_rule, delete_rule, update_rule
from backend.modules.permissions.data_access.rules import ClassificationRule, RecordSelector
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.tests.integration.access.test_access_rules_engine import _actor, _run
from backend.tests.support.data_access import access_fixture as access_fixture


def _create(session, f, *, properties=frozenset()):
    session.execute(
        text(
            "INSERT INTO access_key_authorities(project_id,tenant_id,dimension_id,key_id,"
            "holder_kind,holder_id,may_assign,may_grant,may_remove) "
            "SELECT :p,:t,dimension_id,id,'user',:u,true,true,true "
            "FROM access_keys WHERE id=:k ON CONFLICT DO NOTHING"
        ),
        {"p": f.project, "t": f.tenant, "u": f.principal.principal_id, "k": f.marking},
    )
    return create_rule(
        session,
        f.project,
        _actor(f),
        name="Export protection",
        rule=ClassificationRule(
            selector=RecordSelector(asset_kinds=frozenset({AssetKind.ENTITY})),
            markings=frozenset({f.marking}),
            properties=properties,
            operations=frozenset({"export"}),
        ),
    )


def _denied(engine, f, target, operation="export"):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            session.scalar(text("SELECT id FROM entities WHERE id=:id"), {"id": target}) == target
        )
        return denied_operations(session, f.project, AssetKind.ENTITY, [target], operation)


def test_export_only_rules_do_not_hide_reads_during_apply_or_record_hold(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        rule = _create(session, f)
        entity = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="Person"
        )
        session.add(entity)
        session.flush()
        target = entity.id
        session.commit()
    assert _denied(engine, f, target) == {target: frozenset({""})}, (
        "pending export must close without hiding read"
    )
    assert _denied(engine, f, target, "agent") == {}
    _run(owner_engine)
    assert _denied(engine, f, target) == {target: frozenset({""})}
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=rule.id,
            key_ids=[f.marking],
        )
        session.commit()
    assert _denied(engine, f, target) == {}
    with Session(owner_engine) as session:
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=rule.id
        )
        session.commit()
    assert _denied(engine, f, target) == {target: frozenset({""})}
    with Session(owner_engine) as session:
        delete_rule(session, f.project, _actor(f), rule.id)
        session.commit()
    _run(owner_engine)
    assert _denied(engine, f, target) == {}


def test_export_fields_remain_readable_and_change_from_read_rule_releases_live_storage(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name="Person",
            properties={"private": "value"},
        )
        session.add(entity)
        session.flush()
        target = entity.id
        stored = _create(session, f, properties=frozenset({"private"}))
        session.commit()
    _run(owner_engine)
    assert _denied(engine, f, target) == {target: frozenset({"private"})}
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            session.scalar(
                text("SELECT properties::jsonb->>'private' FROM entities WHERE id=:id"),
                {"id": target},
            )
            == "value"
        )
    with Session(owner_engine) as session:
        stored = update_rule(
            session,
            f.project,
            _actor(f),
            stored.id,
            expected_version=stored.version,
            name=stored.name,
            rule=stored.rule.model_copy(update={"operations": frozenset({"read", "export"})}),
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT properties::jsonb ? 'private' FROM entities WHERE id=:id"),
                {"id": target},
            )
            is False
        )
        update_rule(
            session,
            f.project,
            _actor(f),
            stored.id,
            expected_version=stored.version,
            name=stored.name,
            rule=stored.rule.model_copy(update={"operations": frozenset({"export"})}),
        )
        session.commit()
    _run(owner_engine)
    assert _denied(engine, f, target) == {target: frozenset({"private"})}
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            session.scalar(
                text("SELECT properties::jsonb->>'private' FROM entities WHERE id=:id"),
                {"id": target},
            )
            == "value"
        )


def test_operation_receivers_refuse_missing_identity_cross_tenant_and_direct_writes(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    target = uuid.uuid4()
    with tenant_scope(f.tenant), Session(engine) as session:
        assert denied_operations(session, f.project, AssetKind.ENTITY, [target], "export") == {
            target: frozenset({""})
        }
    with tenant_scope(uuid.uuid4()), principal_scope(f.principal), Session(engine) as session:
        assert denied_operations(session, f.project, AssetKind.ENTITY, [target], "export") == {
            target: frozenset({""})
        }
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(DBAPIError):
            session.execute(text("DELETE FROM lodge_private.operation_rule_contributions"))
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(DBAPIError, match="unsupported access operation"):
            session.execute(
                text(
                    "SELECT * FROM lodge_denied_access_operations("
                    ":p,'entity',ARRAY[:id]::uuid[],NULL)"
                ),
                {"p": f.project, "id": target},
            )


def test_owner_evidence_is_complete_pending_aware_and_private(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name="Person",
            properties={"private": "value"},
        )
        session.add(entity)
        session.flush()
        target = entity.id
        _create(session, f, properties=frozenset({"private"}))
        session.commit()
        with pytest.raises(PendingOperationRequirements):
            required_tuple_ids(session, f.project, AssetKind.ENTITY, [target], "export")
    _run(owner_engine)
    with Session(owner_engine) as session:
        all_fields = required_tuple_ids(session, f.project, AssetKind.ENTITY, [target], "export")
        assert len(all_fields) == 1
        assert (
            required_tuple_ids(
                session, f.project, AssetKind.ENTITY, [target], "export", properties=["private"]
            )
            == all_fields
        )
        assert (
            required_tuple_ids(
                session, f.project, AssetKind.ENTITY, [target], "export", properties=["public"]
            )
            == frozenset()
        )
        assert (
            required_tuple_ids(
                session, f.project, AssetKind.ENTITY, [target], "export", properties=[]
            )
            == frozenset()
        )
        assert (
            required_tuple_ids(session, uuid.uuid4(), AssetKind.ENTITY, [target], "export")
            == frozenset()
        )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(DBAPIError):
            required_tuple_ids(session, f.project, AssetKind.ENTITY, [target], "export")


def test_copy_keeps_operation_floor_after_source_declassification(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        source = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="Source"
        )
        target = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="Copy"
        )
        session.add_all([source, target])
        session.flush()
        source_id, target_id = source.id, target.id
        stored = _create(session, f)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        session.execute(
            text("SELECT lodge_private.copy_access_operations(:p,'entity',:s,:t)"),
            {"p": f.project, "s": source_id, "t": target_id},
        )
        delete_rule(session, f.project, _actor(f), stored.id)
        session.commit()
    _run(owner_engine)
    assert _denied(engine, f, source_id) == {}
    assert _denied(engine, f, target_id) == {target_id: frozenset({""})}
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(DBAPIError):
            session.execute(
                text("SELECT lodge_private.copy_access_operations(:p,'entity',:s,:t)"),
                {"p": f.project, "s": source_id, "t": target_id},
            )
