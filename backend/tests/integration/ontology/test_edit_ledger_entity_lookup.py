"""An entity's edit-ledger rows come from an index on that entity, unchanged.

Migration 0881 split ``lodge_entity_ledger_rows`` into the entity's own rows
and its fork origin's rows so each is an index lookup. These tests hold the
new definition to the rows the 0812 definition returned.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.tests.support.database_roles import owner_role

pytestmark = pytest.mark.integration

_ORIGINAL_ROWS = """
    SELECT DISTINCT ON (c.contribution_key) c.contribution_key, c.entity_properties
    FROM public.ontology_entity_contributions c
    WHERE c.source_asset_kind = :kind AND c.write_scope = :scope
      AND ((c.source_asset_id = :entity AND c.project_branch_id IS NOT DISTINCT FROM :branch)
           OR (c.source_asset_id IN (
                   SELECT f.logical_resource_id FROM public.project_branch_changes f
                   WHERE f.branch_id = :branch AND f.resource_kind = 'entity'
                     AND f.resource_id = :entity AND f.resource_id <> f.logical_resource_id)
               AND {main}))
    ORDER BY c.contribution_key, (c.source_asset_id = :entity) DESC
"""


def _entity(session: Session, project: Project, branch_id: uuid.UUID | None = None) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch_id,
        entity_type="person",
        canonical_name="Pat Doe",
        properties={"city": "Madison"},
    )
    session.add(entity)
    session.flush()
    return entity


def _ledger(
    session: Session, entity: Entity, kind: str, scope: str, entries: dict[str, Any]
) -> None:
    for key, payload in entries.items():
        session.execute(
            text(
                "INSERT INTO ontology_entity_contributions (id, created_at, updated_at, "
                "tenant_id, project_id, project_branch_id, source_asset_kind, source_asset_id, "
                "write_scope, contribution_key, extractor_id, entity_type, entity_name, "
                "entity_properties, canonical_entity_id, status, review_status) VALUES ("
                "gen_random_uuid(), now(), now(), :tenant, :project, :branch, :kind, :entity, "
                ":scope, :key, 'test', 'person', 'Pat Doe', CAST(:payload AS jsonb), :entity, "
                "'ledgered', 'accepted')"
            ),
            {
                "tenant": entity.tenant_id,
                "project": entity.project_id,
                "branch": entity.project_branch_id,
                "kind": kind,
                "entity": entity.id,
                "scope": scope,
                "key": key,
                "payload": json.dumps(payload),
            },
        )


def _rows(session: Session, sql: str, entity: Entity, kind: str, scope: str) -> list[Any]:
    params = {"entity": entity.id, "branch": entity.project_branch_id, "kind": kind, "scope": scope}
    return [tuple(row) for row in session.execute(text(sql), params).all()]


def _current(session: Session, entity: Entity, kind: str, scope: str) -> list[Any]:
    return _rows(
        session,
        "SELECT key, payload FROM lodge_entity_ledger_rows(:entity, :branch, :kind, :scope) "
        "ORDER BY key",
        entity,
        kind,
        scope,
    )


def _original(session: Session, entity: Entity, kind: str, scope: str) -> list[Any]:
    from backend.core.ontology.branch_visibility import main_owned_sql

    sql = _ORIGINAL_ROWS.format(main=main_owned_sql("c", table="ontology_entity_contributions"))
    return sorted(_rows(session, sql, entity, kind, scope))


def test_an_entitys_own_ledger_rows_are_unchanged(db_session: Session, project: Project) -> None:
    entity = _entity(db_session, project)
    other = _entity(db_session, project)
    with owner_role(db_session):
        _ledger(
            db_session,
            entity,
            "human_edit",
            "profile",
            {"display_name": {"value": "Patricia"}, "property:tier": {"value": "gold"}},
        )
        _ledger(db_session, entity, "operation", "action", {"status": {"value": "open"}})
        _ledger(db_session, other, "human_edit", "profile", {"summary": {"value": "x"}})
        for kind, scope in (("human_edit", "profile"), ("operation", "action")):
            assert _current(db_session, entity, kind, scope) == _original(
                db_session, entity, kind, scope
            )
        assert [key for key, _ in _current(db_session, entity, "human_edit", "profile")] == [
            "display_name",
            "property:tier",
        ]


def test_a_branch_copy_inherits_its_origins_rows_and_its_own_win(
    db_session: Session, project: Project
) -> None:
    branch = ProjectBranch(
        name="Working", project_id=project.id, tenant_id=project.tenant_id, clock_at=utcnow()
    )
    db_session.add(branch)
    db_session.flush()
    origin = _entity(db_session, project)
    with selected_branch_scope(branch.id):
        copy = _entity(db_session, project, branch_id=branch.id)
    with owner_role(db_session):
        # A copy-on-write fork: the branch row stands for the Main entity.
        forked = db_session.execute(
            text(
                "UPDATE project_branch_changes SET logical_resource_id = :origin, "
                "change_type = 'updated' "
                "WHERE branch_id = :branch AND resource_kind = 'entity' AND resource_id = :copy"
            ),
            {"origin": origin.id, "branch": branch.id, "copy": copy.id},
        )
        assert forked.rowcount == 1
        _ledger(
            db_session,
            origin,
            "human_edit",
            "profile",
            {"display_name": {"value": "Origin"}, "property:tier": {"value": "gold"}},
        )
        _ledger(db_session, copy, "human_edit", "profile", {"display_name": {"value": "Copy"}})
        current = _current(db_session, copy, "human_edit", "profile")
        assert current == _original(db_session, copy, "human_edit", "profile")
    assert current == [
        ("display_name", {"value": "Copy"}),
        ("property:tier", {"value": "gold"}),
    ]


def test_the_ledger_lookup_reads_the_entity_index(db_session: Session, project: Project) -> None:
    entity = _entity(db_session, project)
    with owner_role(db_session):
        db_session.execute(text("SET LOCAL enable_seqscan = off"))
        plan = "\n".join(
            row[0]
            for row in db_session.execute(
                text(
                    "EXPLAIN SELECT 1 FROM ontology_entity_contributions c "
                    "WHERE c.source_asset_id = :entity AND c.source_asset_kind = 'human_edit' "
                    "AND c.write_scope = 'profile'"
                ),
                {"entity": entity.id},
            )
        )
    assert "ix_oec_ledger_source_asset" in plan
