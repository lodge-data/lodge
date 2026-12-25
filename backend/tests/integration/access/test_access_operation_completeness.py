"""Unresolved export-only effects must never become an empty copy floor."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.operation_requirements import (
    assert_complete_operations,
    denied_operations,
)
from backend.tests.integration.access.test_access_operation_requirements import _create
from backend.tests.integration.access.test_access_rules_engine import _run
from backend.tests.support.data_access import access_fixture as access_fixture


def test_pending_and_held_field_effects_require_exact_selected_operation_completeness(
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
        _create(session, f, properties=frozenset({"private"}))
        session.commit()

    def check_pending():
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert session.get(Entity, source_id) is not None
            assert_complete_operations(
                session, f.project, AssetKind.ENTITY, source_id, properties=["public"]
            )
            with pytest.raises(DBAPIError) as denied, session.begin_nested():
                assert_complete_operations(
                    session, f.project, AssetKind.ENTITY, source_id, properties=["private"]
                )
            assert denied.value.orig.pgcode == "55000"
            with pytest.raises(DBAPIError) as denied, session.begin_nested():
                assert_complete_operations(session, f.project, AssetKind.ENTITY, source_id)
            assert denied.value.orig.pgcode == "55000"
        with Session(owner_engine) as session, pytest.raises(DBAPIError) as denied:
            session.execute(
                text(
                    "SELECT lodge_private.copy_access_operations(:project,'entity',:source,:target)"
                ),
                {"project": f.project, "source": source_id, "target": target_id},
            )
        assert denied.value.orig.pgcode == "55000"

    check_pending()
    _run(owner_engine)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert_complete_operations(session, f.project, AssetKind.ENTITY, source_id)
        assert denied_operations(session, f.project, AssetKind.ENTITY, [source_id], "export") == {
            source_id: frozenset({"private"})
        }
    with Session(owner_engine) as session:
        source = session.get(Entity, source_id)
        source.canonical_name = "Renamed"
        session.add(source)
        session.commit()
    # A field the rule neither reads nor restricts leaves its effect complete.
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert_complete_operations(session, f.project, AssetKind.ENTITY, source_id)
    with Session(owner_engine) as session:
        source = session.get(Entity, source_id)
        source.properties = {**(source.properties or {}), "private": "changed input"}
        session.add(source)
        session.commit()
    # A restricted property's new value is pending until the rule reapplies.
    check_pending()
    _run(owner_engine)
    with Session(owner_engine) as session:
        session.execute(
            text("SELECT lodge_private.copy_access_operations(:project,'entity',:source,:target)"),
            {"project": f.project, "source": source_id, "target": target_id},
        )
        session.commit()
