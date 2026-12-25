"""Transform output sidecar parsing for granular lineage."""

from __future__ import annotations

import logging
import uuid
from typing import Any

import pandas as pd

from backend.core.tables.ingestion.core import (
    INTERNAL_ROW_ID_COLUMN,
    is_internal_column,
    with_row_ids,
)
from backend.core.transforms.lineage.types import (
    _EDGE_TYPE,
    _OUTPUT_LINEAGE_COLUMN_ALIASES,
    MAX_GRANULAR_LINEAGE_EDGES,
    MAX_SOURCES_PER_OUTPUT_CELL,
    OUTPUT_LINEAGE_COLUMN,
    OutputCellLineage,
    _coerce_kind,
)
from backend.modules.asset_locators import LocatorValidationError, validate_asset_locator

logger = logging.getLogger(__name__)


def split_output_lineage_sidecar(
    output_df: pd.DataFrame,
    *,
    transform_id: uuid.UUID,
) -> tuple[pd.DataFrame, list[OutputCellLineage]]:
    """Strip ``__lodge_lineage`` from a transform output and parse cell refs.

    Generic SQL/Python transforms cannot infer arbitrary cell-level
    provenance by themselves. This sidecar is the explicit contract for
    transforms that *do* know the mapping, such as an agent-authored email
    extraction transform. Invalid refs are skipped so bad optional provenance
    never blocks the actual materialization.
    """

    sidecar_column = next(
        (column for column in output_df.columns if str(column) in _OUTPUT_LINEAGE_COLUMN_ALIASES),
        None,
    )
    if sidecar_column is None:
        return output_df, []

    df = output_df.copy()
    raw_sidecar = list(df[sidecar_column])
    df = df.drop(columns=[sidecar_column])
    df = with_row_ids(df)

    output_columns = {
        str(column)
        for column in df.columns
        if str(column) != OUTPUT_LINEAGE_COLUMN and not is_internal_column(str(column))
    }
    edges: list[OutputCellLineage] = []
    for row_index, raw_value in enumerate(raw_sidecar):
        if len(edges) >= MAX_GRANULAR_LINEAGE_EDGES:
            logger.warning(
                "transform %s output lineage sidecar hit cap=%d; remaining refs skipped",
                transform_id,
                MAX_GRANULAR_LINEAGE_EDGES,
            )
            break
        row_key = str(df.iloc[row_index][INTERNAL_ROW_ID_COLUMN])
        for edge in _parse_row_lineage_sidecar(
            raw_value,
            row_key=row_key,
            output_columns=output_columns,
            transform_id=transform_id,
            row_index=row_index,
        ):
            edges.append(edge)
            if len(edges) >= MAX_GRANULAR_LINEAGE_EDGES:
                break

    return df, edges


def _parse_row_lineage_sidecar(
    value: Any,
    *,
    row_key: str,
    output_columns: set[str],
    transform_id: uuid.UUID,
    row_index: int,
) -> list[OutputCellLineage]:
    if value is None or _is_nan(value):
        return []
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return []
        try:
            import json

            value = json.loads(value)
        except (TypeError, ValueError):
            logger.warning(
                "transform %s lineage sidecar row %d is not valid JSON; skipping",
                transform_id,
                row_index,
            )
            return []

    entries: list[Any] = []
    if isinstance(value, dict):
        cells = value.get("cells")
        if isinstance(cells, dict):
            for column, refs in cells.items():
                for ref in _as_ref_list(refs):
                    if isinstance(ref, dict):
                        entries.append({"output_column": column, **ref})
        row_refs = value.get("row")
        for ref in _as_ref_list(row_refs):
            if isinstance(ref, dict):
                entries.append({"output_column": None, **ref})
    elif isinstance(value, list):
        entries = value
    else:
        logger.warning(
            "transform %s lineage sidecar row %d must be an object or list; skipping",
            transform_id,
            row_index,
        )
        return []

    parsed: list[OutputCellLineage] = []
    for entry in entries:
        edge = _parse_lineage_entry(
            entry,
            row_key=row_key,
            output_columns=output_columns,
            transform_id=transform_id,
            row_index=row_index,
        )
        if edge is not None:
            parsed.append(edge)
    return parsed


def _as_ref_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value[:MAX_SOURCES_PER_OUTPUT_CELL]
    if isinstance(value, tuple):
        return list(value[:MAX_SOURCES_PER_OUTPUT_CELL])
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        converted = tolist()
        if isinstance(converted, list):
            return converted[:MAX_SOURCES_PER_OUTPUT_CELL]
        return [converted]
    return [value]


def _parse_lineage_entry(
    entry: Any,
    *,
    row_key: str,
    output_columns: set[str],
    transform_id: uuid.UUID,
    row_index: int,
) -> OutputCellLineage | None:
    if not isinstance(entry, dict):
        return None
    raw_input = entry.get("input")
    source: dict[str, Any] = raw_input if isinstance(raw_input, dict) else entry
    column = entry.get("output_column") or entry.get("column")
    if not isinstance(column, str) or column not in output_columns:
        logger.warning(
            "transform %s lineage sidecar row %d references unknown output column %r",
            transform_id,
            row_index,
            column,
        )
        return None
    kind = _coerce_kind(source.get("kind"))
    if kind is None:
        return None
    try:
        upstream_id = uuid.UUID(str(source.get("id")))
    except (TypeError, ValueError):
        return None
    raw_locator = source.get("locator")
    try:
        source_locator = validate_asset_locator(kind, raw_locator, role="lineage source locator")
    except LocatorValidationError as exc:
        logger.warning(
            "transform %s lineage sidecar row %d has invalid source locator: %s",
            transform_id,
            row_index,
            exc,
        )
        return None
    return OutputCellLineage(
        upstream_kind=kind,
        upstream_id=upstream_id,
        source_locator=source_locator,
        output_column=column,
        row_key=row_key,
        edge_type=_lineage_edge_type(entry, source),
    )


def _lineage_edge_type(entry: dict[str, Any], source: dict[str, Any]) -> str:
    raw_edge_type = entry.get("edge_type", source.get("edge_type"))
    if isinstance(raw_edge_type, str) and 0 < len(raw_edge_type) <= 32:
        return raw_edge_type
    return _EDGE_TYPE


def _is_nan(value: Any) -> bool:
    try:
        return bool(value != value)
    except Exception:  # noqa: BLE001
        return False


__all__ = ["split_output_lineage_sidecar"]
