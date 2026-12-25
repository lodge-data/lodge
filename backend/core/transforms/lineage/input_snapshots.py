"""Bind transform cell provenance to the admitted snapshots actually read."""

from __future__ import annotations

import uuid
from dataclasses import replace

from backend.core.transforms.errors import TransformExecutionError
from backend.core.transforms.lineage.types import OutputCellLineage
from backend.modules.assets import AssetKind


def snapshots_by_table(snapshots) -> dict[uuid.UUID, uuid.UUID | None]:
    """An unqualified table reference cannot choose between two input versions."""
    result: dict[uuid.UUID, uuid.UUID | None] = {}
    for table_id, transaction_id in snapshots.values():
        if table_id in result and result[table_id] != transaction_id:
            raise TransformExecutionError(
                "Column or cell evidence cannot identify a table read at multiple versions"
            )
        result[table_id] = transaction_id
    return result


def bind_input_lineage(
    edges: list[OutputCellLineage],
    input_transaction_ids: dict[uuid.UUID, uuid.UUID | None],
) -> list[OutputCellLineage]:
    """Reject unqueried table references and certify each source transaction."""
    bound: list[OutputCellLineage] = []
    for edge in edges:
        if edge.upstream_kind != AssetKind.DATATABLE:
            bound.append(edge)
            continue
        if edge.upstream_id not in input_transaction_ids:
            raise TransformExecutionError(
                f"Transform cell lineage references DataTable {edge.upstream_id} "
                "that was not read by this execution."
            )
        transaction_id = input_transaction_ids[edge.upstream_id]
        if transaction_id is None:
            raise TransformExecutionError(
                f"Transform cell lineage source {edge.upstream_id} has no pinned transaction."
            )
        locator = dict(edge.source_locator or {})
        explicit = locator.get("transaction_id")
        if explicit is not None and str(explicit) != str(transaction_id):
            raise TransformExecutionError(
                f"Transform cell lineage transaction for {edge.upstream_id} "
                "does not match the snapshot read by this execution."
            )
        locator["transaction_id"] = str(transaction_id)
        bound.append(replace(edge, source_locator=locator))
    return bound
