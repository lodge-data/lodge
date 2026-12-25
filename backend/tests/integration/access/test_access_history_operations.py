"""Saved history retains operation restrictions after live declassification."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.history_operations import history_operation_denied
from backend.modules.permissions.data_access.rule_store import delete_rule
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.versions.core.service import create_version
from backend.tests.integration.access.test_access_operation_requirements import _create, _denied
from backend.tests.integration.access.test_access_rules_engine import _actor, _run
from backend.tests.support.data_access import access_fixture as access_fixture


def _history_denied(engine, f, target, saved):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.scalar(
            text("SELECT snapshot FROM asset_versions WHERE id=:id"), {"id": saved}
        ) == {"private": "Saved value"}
        return history_operation_denied(session, f.project, AssetKind.ENTITY, target, "export")


@pytest.mark.parametrize("capture_first", [False, True])
@pytest.mark.parametrize("fields", [frozenset(), frozenset({"private"})])
def test_history_retains_whole_and_field_operation_floors(
    engine, owner_engine, access_fixture, capture_first, fields
):
    f = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name="Person",
            properties={"private": "Saved value"},
        )
        session.add(entity)
        session.flush()
        target = entity.id
        if capture_first:
            saved = create_version(
                session, "entity", target, {"private": "Saved value"}, tenant_id=f.tenant
            ).id
        stored = _create(session, f, properties=fields)
        session.commit()
    _run(owner_engine)
    if not capture_first:
        with Session(owner_engine) as session:
            saved = create_version(
                session, "entity", target, {"private": "Saved value"}, tenant_id=f.tenant
            ).id
            session.commit()
    assert _history_denied(engine, f, target, saved) is True
    with Session(owner_engine) as session:
        delete_rule(session, f.project, _actor(f), stored.id)
        session.commit()
    _run(owner_engine)
    assert _denied(engine, f, target) == {}, "the live record was declassified"
    assert _history_denied(engine, f, target, saved) is True
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[f.marking],
        )
        session.commit()
    assert _history_denied(engine, f, target, saved) is False
    with Session(owner_engine) as session:
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=f.project
        )
        session.commit()
    assert _history_denied(engine, f, target, saved) is True
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        session.execute(
            text("SELECT lodge_inherit_history_access('entity',:asset,:version)"),
            {"asset": target, "version": saved},
        )
        session.commit()
    assert _denied(engine, f, target) == {target: frozenset({""})}, (
        "restoring saved content restores its complete operation floor"
    )
    for statement in (
        "SELECT * FROM lodge_private.history_operation_requirements",
        "SELECT lodge_private.retain_history_operations(:project,'entity',:asset)",
        "SELECT lodge_private.lodge_inherit_history_read_access('entity',:asset,:version)",
    ):
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            with pytest.raises(DBAPIError):
                session.execute(
                    text(statement), {"project": f.project, "asset": target, "version": saved}
                )
