"""Entity source-lineage gates for ontology E2E audits."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.e2e_path_audit import collect_ontology_e2e_path_audit


def test_e2e_path_audit_fails_tabular_entity_without_source_lineage(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project)
    _tabular_entity(db_session, project)
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert payload["gate_status"] == "fail"
    assert (
        payload["entity_projection"]["tabular_entity_lineage"]["entities_missing_source_lineage"]
        == 1
    )
    assert any(
        item["code"] == "tabular_entities_missing_source_lineage" for item in payload["findings"]
    )


def test_e2e_path_audit_accepts_tabular_entity_with_source_lineage(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project)
    entity = _tabular_entity(db_session, project)
    db_session.add(
        AssetEdge(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            upstream_kind="datatable",
            upstream_id=entity.source_asset_id,
            downstream_kind="entity",
            downstream_id=entity.id,
            edge_type="produces",
            locator={"row_key": "row-1"},
        )
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert payload["entity_projection"]["tabular_entity_lineage"] == {
        "active_tabular_entities": 1,
        "entities_with_source_lineage": 1,
        "entities_missing_source_lineage": 0,
        "entities_with_located_lineage": 1,
    }
    assert not any(
        item["code"] == "tabular_entities_missing_source_lineage" for item in payload["findings"]
    )


def test_e2e_path_audit_does_not_count_json_null_lineage_locator(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project)
    entity = _tabular_entity(db_session, project)
    db_session.add(
        AssetEdge(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            upstream_kind="datatable",
            upstream_id=entity.source_asset_id,
            downstream_kind="entity",
            downstream_id=entity.id,
            edge_type="produces",
            locator=None,
        )
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert payload["entity_projection"]["tabular_entity_lineage"] == {
        "active_tabular_entities": 1,
        "entities_with_source_lineage": 1,
        "entities_missing_source_lineage": 0,
        "entities_with_located_lineage": 0,
    }


def _active_revision(session: Session, project: Project) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        metadata_json={"membership_count": 1},
    )
    project.active_entity_graph_revision_id = revision.id
    session.add(revision)
    session.add(project)
    session.flush()
    return revision


def _tabular_entity(session: Session, project: Project) -> Entity:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Publications",
        pg_table_name=f"data_{uuid.uuid4().hex[:12]}_publications",
        columns=[{"name": "title", "type": "TEXT"}],
        row_count=1,
        source_filename="publications.csv",
    )
    session.add(table)
    session.flush()
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Source-backed publication",
        source_asset_kind="datatable",
        source_asset_id=table.id,
    )
    session.add(entity)
    session.flush()
    return entity
