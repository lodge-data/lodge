"""Snapshot and explicit cell evidence exposed by the row-origin reader."""

from __future__ import annotations

from typing import Any

from sqlmodel import col, select

from backend.models.assets.edges import AssetEdge
from backend.modules.assets import AssetKind


def column_sources(session, table, snapshot, row: dict, readable_inputs: set[str]) -> dict:
    """Do not name inputs withheld by the row-origin admission boundary.

    Schema evidence describes expression dependencies. Explicit cell evidence
    additionally pins the source row and version, so self-joins stay distinct.
    """
    result: dict[str, list[dict[str, Any]]] = {}
    for column in (snapshot.schema_snapshot if snapshot else []) or []:
        refs = column.get("source_columns")
        if column.get("name") not in row or not isinstance(refs, list):
            continue
        result[column["name"]] = [
            {"table_id": ref["table_id"], "column": ref["column"]}
            for ref in refs
            if isinstance(ref, dict)
            and ref.get("table_id") in readable_inputs
            and isinstance(ref.get("column"), str)
        ]
    if snapshot is None or not row.get("__row_id") or not readable_inputs:
        return result
    edges = session.exec(
        select(AssetEdge)
        .where(AssetEdge.downstream_kind == AssetKind.DATATABLE)
        .where(AssetEdge.downstream_id == table.id)
        .where(AssetEdge.upstream_kind == AssetKind.DATATABLE)
        .where(
            col(AssetEdge.downstream_locator).contains(
                {"transaction_id": str(snapshot.id), "cell": {"row_key": str(row["__row_id"])}}
            )
        )
    ).all()
    explicit: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        if str(edge.upstream_id) not in readable_inputs:
            continue
        output = (edge.downstream_locator or {}).get("cell", {}).get("column")
        locator = edge.locator or {}
        cell = locator.get("cell") or {}
        source_column = cell.get("column", locator.get("column"))
        if output not in row or not isinstance(source_column, str):
            continue
        explicit.setdefault(output, []).append(
            {
                "table_id": str(edge.upstream_id),
                "column": source_column,
                "row_id": cell.get("row_key", locator.get("row_key")),
                "transaction_id": locator.get("transaction_id"),
            }
        )
    return result | explicit
