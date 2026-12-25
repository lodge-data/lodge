"""Resolve an evidence link to a certified, version-pinned timeline source."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from sqlmodel import Session

from backend.core.ontology.provenance.tabular_candidates import source_pages
from backend.core.ontology.provenance.tabular_records import certified_definition
from backend.models.knowledge.entities import Entity
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.read_model_entities import active_component_entity_ids
from backend.modules.ontology.timeseries.sql import TimeSeriesReadError


def pinned_timeline_ref(
    session: Session,
    *,
    entity: Entity,
    property_name: str,
    source_ref_id: uuid.UUID,
    materialization_run_id: uuid.UUID,
    transaction_id: uuid.UUID,
) -> SimpleNamespace:
    candidates = source_pages(
        session,
        {
            "entity_ids": active_component_entity_ids(
                session,
                tenant_id=entity.tenant_id,
                project_id=entity.project_id,
                project_branch_id=entity.project_branch_id,
                entity_id=entity.id,
            ),
            "project_id": entity.project_id,
            "tenant_id": entity.tenant_id,
            "branch_id": entity.project_branch_id,
            "property_name": property_name,
            "source_ref_id": source_ref_id,
            "deduplicate": False,
            "cursor_time": None,
            "cursor_id": None,
            "page_limit": 1,
        },
    )
    candidate = next((row for row in candidates if row["kind"] == "series"), None)
    if candidate is None:
        raise TimeSeriesReadError("gone", "The property evidence source is no longer available.")
    try:
        definition = certified_definition(candidate)
    except ValueError as exc:
        raise TimeSeriesReadError("gone", str(exc)) from exc
    producer, source = candidate["producer"], candidate["source"]
    if producer["id"] != str(materialization_run_id) or producer["source_transaction_id"] != str(
        transaction_id
    ):
        raise TimeSeriesReadError("gone", "The property evidence snapshot has been superseded.")
    transaction = session.get(DataTableTransaction, transaction_id)
    if (
        transaction is None
        or transaction.datatable_id != uuid.UUID(source["datatable_id"])
        or transaction.tenant_id != entity.tenant_id
    ):
        raise TimeSeriesReadError("gone", "The property evidence snapshot is not available.")
    columns = {column.get("name") for column in transaction.schema_snapshot or []}
    if not {definition["value_column"], definition["timestamp_column"]}.issubset(columns):
        raise TimeSeriesReadError("gone", "The property evidence snapshot schema is incomplete.")
    return SimpleNamespace(
        id=source_ref_id,
        entity_id=entity.id,
        project_id=entity.project_id,
        datatable_id=uuid.UUID(source["datatable_id"]),
        property_name=property_name,
        identity_filter=source["identity_filter"],
        value_type=definition["value_type"],
        timestamp_column=definition["timestamp_column"],
        value_column=definition["value_column"],
        schema_snapshot=transaction.schema_snapshot,
    )
