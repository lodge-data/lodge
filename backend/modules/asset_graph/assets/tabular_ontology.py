"""``tabular_ontology`` — governed DataTable-to-ontology materialization.

This asset is the ingestion-path counterpart to the admin review
workflow. Approved mappings are partitioned by mapping UUID; when a
DataTable is materialized, the sensor registers every active mapping for
that source table. The compute function creates the same durable dedicated-
worker run as the manual API; sensor dispatch publishes it only after this
asset transaction commits.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.asset_graph import DynamicPartitionsSpec, asset
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.ontology.projection.async_runs import (
    POST_COMMIT_MATERIALIZATION_DISPATCHES,
    enqueue_materialization_run,
)
from backend.modules.ontology.projection.materialization_run_cancellation import (
    MaterializationRefreshPaused,
)
from backend.modules.ontology.projection.runner import (
    CONTEXT_TRIGGER_KIND,
    PROJECTION_TRIGGER_EVENT,
)


class TabularOntologyAssetError(Exception):
    """Raised when an approved tabular ontology mapping cannot materialize."""


TABULAR_ONTOLOGY_PARTITION_SPEC = DynamicPartitionsSpec(name="tabular_ontology_mappings")


def _resolve_mapping(session: Any, partition_key: str | None) -> TabularOntologyMapping | None:
    if not partition_key:
        raise TabularOntologyAssetError(
            "tabular_ontology requires a partition_key (TabularOntologyMapping UUID)."
        )
    try:
        mapping_id = uuid.UUID(partition_key)
    except (ValueError, AttributeError) as exc:
        raise TabularOntologyAssetError(
            f"tabular_ontology partition_key {partition_key!r} is not a valid UUID."
        ) from exc

    mapping = session.get(TabularOntologyMapping, mapping_id)
    if mapping is None:
        raise TabularOntologyAssetError(f"TabularOntologyMapping {mapping_id} not found.")
    if mapping.status == "superseded":
        return None
    if mapping.status != "active":
        raise TabularOntologyAssetError(
            f"TabularOntologyMapping {mapping_id} is {mapping.status!r}, not active."
        )
    return mapping


def materialize_tabular_ontology(*, context: RunContext) -> dict[str, Any]:
    session = context.session
    mapping = _resolve_mapping(session, context.partition_key)
    if mapping is None:
        return {
            "status": "skipped",
            "reason": "mapping_superseded",
            "mapping_id": context.partition_key,
        }
    datatable = session.get(DataTable, mapping.datatable_id)
    if datatable is None:
        raise TabularOntologyAssetError(
            f"DataTable {mapping.datatable_id} for mapping {mapping.id} not found."
        )
    if datatable.project_id != mapping.project_id or datatable.tenant_id != mapping.tenant_id:
        raise TabularOntologyAssetError(
            f"DataTable {datatable.id} is outside mapping {mapping.id}'s project/tenant scope."
        )

    try:
        run = enqueue_materialization_run(
            session,
            mapping=mapping,
            datatable=datatable,
            tenant_id=mapping.tenant_id,
            actor_id=None,
            include_inferred_relationships=False,
            trigger_kind=str(
                context.metadata.get(CONTEXT_TRIGGER_KIND) or PROJECTION_TRIGGER_EVENT
            ),
        )
    except MaterializationRefreshPaused as exc:
        # A held mapping (operator cancellation, interrupted recovery, or a
        # configuration failure that only an edit clears) is an outcome of this
        # source change, not an error of the asset run.
        return {
            "status": "skipped",
            "reason": "automatic_refresh_held",
            "detail": str(exc),
            "mapping_id": str(mapping.id),
            "datatable_id": str(datatable.id),
        }
    return {
        "mapping_id": str(mapping.id),
        "datatable_id": str(datatable.id),
        "run_id": str(run.id),
        "status": run.status,
        "row_count": run.row_count,
        "entity_count": run.entity_count,
        "relationship_count": run.relationship_count,
        "failed_row_count": run.failed_row_count,
    }


_ASSET_REGISTRATION_KWARGS: dict[str, Any] = {
    "key": "tabular_ontology",
    "description": (
        "Materializes approved DataTable ontology mappings into canonical "
        "entities and relationships with row-level provenance."
    ),
    "group": "ingestion",
    "partitions": TABULAR_ONTOLOGY_PARTITION_SPEC,
}


def register_tabular_ontology_asset() -> None:
    asset(**_ASSET_REGISTRATION_KWARGS)(materialize_tabular_ontology)


register_tabular_ontology_asset()


__all__ = [
    "TABULAR_ONTOLOGY_PARTITION_SPEC",
    "POST_COMMIT_MATERIALIZATION_DISPATCHES",
    "TabularOntologyAssetError",
    "materialize_tabular_ontology",
    "register_tabular_ontology_asset",
]
