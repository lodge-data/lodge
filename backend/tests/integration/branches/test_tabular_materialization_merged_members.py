"""A rerun refreshes a merged member's properties but leaves it archived."""

# ruff: noqa: F403,F405

from __future__ import annotations

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403

pytestmark = pytest.mark.integration


def test_rerun_keeps_resolution_merged_members_archived(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The resolution read model archives merged members; a rerun must not revive them."""

    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["team"]
    )
    table = _datatable(
        db_session,
        project,
        name="Teams",
        columns=[
            {"name": "team_id", "type": "TEXT"},
            {"name": "team_name", "type": "TEXT"},
            {"name": "conference", "type": "TEXT"},
        ],
        pk_columns=["team_id"],
        row_count=2,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="team",
        identity_columns=["team_id"],
        name_column="team_name",
        property_mappings=[{"property": "conference", "column": "conference", "type": "string"}],
    )
    rows_by_table = {
        table.id: [
            {"team_id": "duke", "team_name": "Duke", "conference": "ACC"},
            {"team_id": "duke-alt", "team_name": "Duke Blue Devils", "conference": "ACC"},
        ]
    }
    _patch_rows(monkeypatch, rows_by_table)

    first = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert first.status == "completed"
    by_name = {entity.canonical_name: entity for entity in _entities(db_session, project)}
    canonical = by_name["Duke"]
    member = by_name["Duke Blue Devils"]

    baseline = ir.ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=baseline.revision_number + 1,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=baseline.id,
        source_kind="resolution_run",
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=member.id,
            membership_status="merged",
        )
    )
    db_session.commit()
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    db_session.refresh(member)
    assert member.archived_at is not None
    archived_at = member.archived_at

    rows_by_table[table.id] = [
        {"team_id": "duke", "team_name": "Duke", "conference": "ACC"},
        {"team_id": "duke-alt", "team_name": "Duke Blue Devils", "conference": "ACC East"},
    ]
    second = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert second.status == "completed"

    db_session.expire_all()
    db_session.refresh(member)
    db_session.refresh(canonical)
    assert member.properties["conference"] == "ACC East"
    assert member.archived_at == archived_at
    assert canonical.archived_at is None
    live = [entity for entity in _entities(db_session, project) if entity.archived_at is None]
    assert [entity.canonical_name for entity in live] == ["Duke"]
