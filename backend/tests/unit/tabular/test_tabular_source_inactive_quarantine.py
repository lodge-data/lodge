"""Tests for quarantining active outputs from inactive tabular mappings."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.tabular_mapping.sources.inactive_quarantine import (
    quarantine_inactive_mapping_outputs,
)
from backend.modules.ontology.tabular_mapping.sources.quarantine import (
    inactive_mapping_output_health,
)


def test_quarantine_inactive_mapping_outputs_archives_unsupported_entities(
    db_session: Session,
    project: Project,
) -> None:
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Inactive source",
        pg_table_name=f"data_{project.id.hex[:8]}_inactive_source",
        row_count=1,
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        status="superseded",
        name="Inactive Source Entity",
        schema_fingerprint="schema",
        mapping_config={"entity_type": "inactive_source_entity"},
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="inactive_source_entity",
        canonical_name="Only inactive",
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=datatable.id,
    )
    db_session.add_all([datatable, mapping, entity])
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
        row_count=1,
        entity_count=1,
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        NetworkGraphProjection(
            tenant_id=project.tenant_id,
            project_id=project.id,
            graph_signature="stale",
            layout_algorithm="fixture",
            node_count=1,
            edge_count=0,
        )
    )
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=datatable.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=entity.id,
            row_key="row-1",
            source_columns={},
            identity_values={"source_id": "row-1"},
        )
    )
    db_session.commit()

    result = quarantine_inactive_mapping_outputs(
        db_session,
        project=project,
        actor_id=None,
        max_details=10,
    )
    db_session.commit()
    db_session.refresh(entity)

    assert result["inactive_mappings_scanned"] == 1
    assert result["quarantined_mappings"] == 1
    assert result["quarantine"]["archived_entities"] == 1
    assert entity.archived_at is not None
    projections = db_session.exec(select(NetworkGraphProjection)).all()
    assert len(projections) == 1
    assert projections[0].metadata_json["active_entity_graph_revision_id"] == "__invalidated__"


def test_inactive_mapping_output_health_skips_unsupported_scans_without_candidates(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Inactive archived source",
        pg_table_name=f"data_{project.id.hex[:8]}_inactive_archived",
        row_count=1,
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        status="superseded",
        name="Inactive Archived Source Entity",
        schema_fingerprint="schema",
        mapping_config={"entity_type": "inactive_archived_source_entity"},
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="inactive_archived_source_entity",
        canonical_name="Archived inactive",
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=datatable.id,
        archived_at=datetime.now(timezone.utc),
    )
    db_session.add_all([datatable, mapping, entity])
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
        row_count=1,
        entity_count=1,
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=datatable.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=entity.id,
            row_key="row-1",
            source_columns={},
            identity_values={"source_id": "row-1"},
        )
    )
    db_session.commit()

    def _unexpected_scan() -> str:
        raise AssertionError("unsupported output scan should be skipped")

    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.sources.quarantine.unsupported_inactive_entity_sql",
        _unexpected_scan,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.sources.quarantine."
        "unsupported_inactive_relationship_sql",
        _unexpected_scan,
    )

    result = inactive_mapping_output_health(db_session, project=project, max_details=10)

    assert result == {
        "active_entities_from_inactive_mappings": 0,
        "active_relationships_from_inactive_mappings": 0,
        "detail_limit": 10,
        "entity_samples": [],
        "relationship_samples": [],
    }
