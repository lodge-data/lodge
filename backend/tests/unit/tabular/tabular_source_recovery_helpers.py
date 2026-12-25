"""Shared fixtures for tabular source recovery tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import CONTENT_DATA, DataTableFile
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction


def seed_unreadable_mapping_with_contributions(
    db_session: Session,
    project: Project,
    *,
    source_rows: list[dict] | None = None,
    extra_columns: list[str] | None = None,
    include_stale_run: bool = False,
) -> dict[str, uuid.UUID]:
    columns = [
        {"name": "external_id", "type": "TEXT"},
        {"name": "name", "type": "TEXT"},
        *[{"name": column, "type": "TEXT"} for column in extra_columns or []],
        {"name": "__row_id", "type": "TEXT"},
    ]
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Recoverable source table",
        pg_table_name=f"data_{project.id.hex[:8]}_recoverable_source",
        columns=columns,
        row_count=2,
        source_filename="recoverable.csv",
        status="active",
    )
    db_session.add(datatable)
    db_session.flush()
    transaction = DataTableTransaction(
        tenant_id=project.tenant_id,
        datatable_id=datatable.id,
        transaction_type="snapshot",
        parquet_object_key=(
            f"datatables/{project.id}/{datatable.id}/transactions/{uuid.uuid4()}.parquet"
        ),
        row_count=2,
        committed_at=datetime.now(timezone.utc),
        schema_snapshot=datatable.columns,
        idempotency_key=f"missing-blob-{datatable.id}",
    )
    db_session.add(transaction)
    db_session.flush()
    db_session.add(
        DataTableFile(
            tenant_id=project.tenant_id,
            datatable_id=datatable.id,
            content=CONTENT_DATA,
            parquet_object_key=transaction.parquet_object_key,
            row_count=2,
            size_bytes=128,
            begin_transaction_id=transaction.id,
            file_order=0,
        )
    )
    datatable.live_transaction_id = transaction.id
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        version=1,
        status="active",
        name="Recoverable Source",
        schema_fingerprint="recoverable",
        mapping_config={
            "entity_type": "recoverable_source",
            "identity_columns": ["external_id"],
            "name_column": "name",
            "property_mappings": [],
        },
    )
    db_session.add(mapping)
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        source_transaction_id=transaction.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
        completed_at=datetime.now(timezone.utc),
        row_count=2,
        entity_count=2,
        relationship_count=0,
    )
    db_session.add(run)
    db_session.flush()

    rows = source_rows or [
        {"external_id": "A", "name": "Alpha"},
        {"external_id": "B", "name": "Beta"},
    ]
    if include_stale_run:
        stale_run = TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=datatable.id,
            mapping_id=mapping.id,
            source_transaction_id=transaction.id,
            schema_fingerprint=mapping.schema_fingerprint,
            status="completed",
            completed_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
            row_count=2,
            entity_count=2,
            relationship_count=0,
        )
        db_session.add(stale_run)
        db_session.flush()
        for index, source_columns in enumerate(rows):
            db_session.add(
                EntityTabularContribution(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    datatable_id=datatable.id,
                    mapping_id=mapping.id,
                    materialization_run_id=stale_run.id,
                    source_transaction_id=transaction.id,
                    row_key=f"stale-row-{index}",
                    source_columns=source_columns,
                    identity_values={"external_id": source_columns.get("external_id")},
                )
            )
    for index, source_columns in enumerate(rows):
        db_session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=datatable.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                source_transaction_id=transaction.id,
                row_key=f"row-{index}",
                source_columns=source_columns,
                identity_values={"external_id": source_columns.get("external_id")},
            )
        )
    db_session.commit()
    return {
        "datatable_id": datatable.id,
        "mapping_id": mapping.id,
        "materialization_run_id": run.id,
        "old_transaction_id": transaction.id,
    }
