"""Transfer snapshots expose only requirements the live viewer already satisfies."""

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
    admitted_tuple_evidence,
    required_tuple_ids,
)
from backend.modules.permissions.data_access.rule_store import delete_rule
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_access_operation_requirements import _create
from backend.tests.integration.access.test_access_rules_engine import _actor, _run
from backend.tests.support.data_access import access_fixture as access_fixture


def test_viewer_evidence_is_exact_to_selected_fields_and_current_authority(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name="Person",
            properties={"public": "Open", "private": "Private"},
        )
        session.add(entity)
        session.flush()
        target = entity.id
        stored = _create(session, f, properties=frozenset({"private"}))
        session.commit()
    _run(owner_engine)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            session.scalar(text("SELECT id FROM entities WHERE id=:id"), {"id": target}) == target
        )
        assert (
            admitted_tuple_evidence(
                session, f.project, AssetKind.ENTITY, target, "export", properties=["public"]
            )
            == frozenset()
        )
        with pytest.raises(DBAPIError, match="not available"):
            admitted_tuple_evidence(session, f.project, AssetKind.ENTITY, target, "export")
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[f.marking],
        )
        expected = required_tuple_ids(session, f.project, AssetKind.ENTITY, [target], "export")
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        captured = admitted_tuple_evidence(
            session, f.project, AssetKind.ENTITY, target, "export", properties=["private"]
        )
        assert captured == expected and len(captured) == 1
    with Session(owner_engine) as session:
        delete_rule(session, f.project, _actor(f), stored.id)
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=f.project
        )
        session.commit()
    _run(owner_engine)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            admitted_tuple_evidence(session, f.project, AssetKind.ENTITY, target, "export")
            == frozenset()
        )
        assert (
            set(
                session.scalars(
                    text("SELECT tuple_id FROM principal_visible_tuples WHERE tuple_id=ANY(:ids)"),
                    {"ids": list(captured)},
                )
            )
            == set()
        ), "captured archive requirements must still be checked after live declassification"
    for project, principal in ((uuid.uuid4(), f.principal), (f.project, None)):
        with tenant_scope(f.tenant), principal_scope(principal), Session(engine) as session:
            with pytest.raises(DBAPIError):
                admitted_tuple_evidence(session, project, AssetKind.ENTITY, target, "export")
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE users SET is_active=false WHERE id=:id"), {"id": f.principal.principal_id}
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(DBAPIError, match="not available"):
            admitted_tuple_evidence(session, f.project, AssetKind.ENTITY, target, "export")


def test_copy_read_floor_survives_source_declassification(engine, owner_engine, access_fixture):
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
        requirement = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": requirement, "id": source_id},
        )
        session.execute(
            text("SELECT lodge_private.copy_read_floor(:p,'entity',:source,:target)"),
            {"p": f.project, "source": source_id, "target": target_id},
        )
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=NULL WHERE id=:id"), {"id": source_id}
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert set(
            session.scalars(
                text("SELECT canonical_name FROM entities WHERE project_id=:p"), {"p": f.project}
            )
        ) == {"Source"}
        with pytest.raises(DBAPIError):
            session.execute(
                text("SELECT lodge_private.copy_read_floor(:p,'entity',:source,:target)"),
                {"p": f.project, "source": source_id, "target": target_id},
            )
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[f.first],
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert set(
            session.scalars(
                text("SELECT canonical_name FROM entities WHERE project_id=:p"), {"p": f.project}
            )
        ) == {"Source", "Copy"}
