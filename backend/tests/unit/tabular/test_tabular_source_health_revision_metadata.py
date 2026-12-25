"""Revision metadata refresh tests for tabular source quarantine."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import CONTENT_DATA, DataTableFile
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.tabular_mapping.sources.health import (
    deactivate_unreadable_active_mappings,
)


def test_deactivate_unreadable_active_mappings_refreshes_active_revision_metadata(
    db_session: Session,
    project: Project,
) -> None:
    _seed_unreadable_mapping_output(db_session, project)
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="baseline",
        metadata_json={
            "membership_mode": "canonical_overrides",
            "membership_count": 1,
        },
    )
    db_session.add(revision)
    db_session.flush()
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    result = deactivate_unreadable_active_mappings(
        db_session,
        project=project,
        actor_id=project.owner_id,
    )
    db_session.commit()
    db_session.refresh(revision)

    assert result["quarantine"]["archived_entities"] == 1
    assert revision.metadata_json["membership_count"] == 0
    assert revision.graph_signature


def test_deactivate_unreadable_active_mappings_ignores_inactive_revision_pointer(
    db_session: Session,
    project: Project,
) -> None:
    _seed_unreadable_mapping_output(db_session, project)
    inactive_revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
        source_kind="baseline",
        metadata_json={
            "membership_mode": "canonical_overrides",
            "membership_count": 1,
        },
    )
    db_session.add(inactive_revision)
    db_session.flush()
    project.active_entity_graph_revision_id = inactive_revision.id
    db_session.add(project)
    db_session.commit()

    result = deactivate_unreadable_active_mappings(
        db_session,
        project=project,
        actor_id=project.owner_id,
    )
    db_session.commit()
    db_session.refresh(inactive_revision)

    assert result["quarantine"]["archived_entities"] == 1
    assert inactive_revision.metadata_json["membership_count"] == 1
    assert inactive_revision.graph_signature is None


def _seed_unreadable_mapping_output(
    session: Session,
    project: Project,
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Lost revision source",
        pg_table_name=f"data_{project.id.hex[:8]}_lost_revision_source",
        columns=[
            {"name": "external_id", "type": "TEXT"},
            {"name": "name", "type": "TEXT"},
        ],
        row_count=1,
        source_filename="lost_revision.csv",
        status="active",
    )
    session.add(table)
    session.flush()
    transaction = DataTableTransaction(
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        transaction_type="snapshot",
        parquet_object_key=f"datatables/{project.id}/{table.id}/transactions/{uuid.uuid4()}.parquet",
        row_count=1,
        committed_at=datetime.now(timezone.utc),
        schema_snapshot=table.columns,
        idempotency_key=f"missing-revision-blob-{table.id}",
    )
    session.add(transaction)
    session.flush()
    session.add(
        DataTableFile(
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            content=CONTENT_DATA,
            parquet_object_key=transaction.parquet_object_key,
            row_count=1,
            size_bytes=128,
            begin_transaction_id=transaction.id,
            file_order=0,
        )
    )
    table.live_transaction_id = transaction.id
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Lost Revision Source",
        schema_fingerprint="lost-revision",
        mapping_config={
            "entity_type": "lost_revision_source",
            "identity_columns": ["external_id"],
            "name_column": "name",
            "property_mappings": [],
        },
    )
    session.add(mapping)
    session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
        row_count=1,
        entity_count=1,
        relationship_count=0,
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="lost_revision_source",
        canonical_name="Only In Lost Revision Source",
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=table.id,
    )
    session.add_all([run, entity])
    session.flush()
    session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=entity.id,
            row_key="row-1",
            source_columns={},
            identity_values={"external_id": "lost-1"},
        )
    )
    session.commit()
