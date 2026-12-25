"""Identity and row-shaping helpers for tabular ontology materialization."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _json_hash,
    _json_safe_scalar,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource

_IDENTITY_FILTER_KEY_MAX_LENGTH = 512


def _identity_values(
    row: dict[str, Any],
    columns: list[str],
    *,
    allow_blank_values: bool = False,
) -> dict[str, Any]:
    values = {column: _json_safe_scalar(row.get(column)) for column in columns}
    if not allow_blank_values and any(value is None or value == "" for value in values.values()):
        raise RowDataError(f"identity columns contain blank values: {columns!r}")
    return values


def _row_key(datatable_id: uuid.UUID, values: dict[str, Any]) -> str:
    return _json_hash({"datatable_id": str(datatable_id), "identity": values})


def _row_key_with_datatable_prefix(prefix: str, values: dict[str, Any]) -> str:
    """Hash an identity without allocating the constant outer JSON object."""
    raw = prefix + json.dumps(values, sort_keys=True, separators=(",", ":"), default=str) + "}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _safe_row_key(
    *,
    datatable_id: uuid.UUID,
    validation: MappingValidation,
    row: dict[str, Any],
) -> str | None:
    """Return the projection row key, or None for a skipped blank identity."""

    try:
        identities = _identity_values(
            row,
            validation.identity_columns,
            allow_blank_values=validation.allow_blank_identity_values,
        )
    except RowDataError:
        return None
    return _row_key(datatable_id, identities)


def identities_by_row_key(
    rows: list[dict[str, Any]],
    *,
    datatable_id: uuid.UUID,
    validation: MappingValidation,
) -> dict[str, dict[str, Any]]:
    """Each row's identity values under its projection row key; blank identities skip."""
    identities: dict[str, dict[str, Any]] = {}
    for row in rows:
        try:
            values = _identity_values(
                row,
                validation.identity_columns,
                allow_blank_values=validation.allow_blank_identity_values,
            )
        except RowDataError:
            continue
        identities[_row_key(datatable_id, values)] = values
    return identities


def _identity_filter_key(identity_filter: dict[str, Any]) -> str:
    """Build an unambiguous bounded uniqueness key for a source identity."""
    canonical = json.dumps(
        identity_filter,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    if len(canonical) <= _IDENTITY_FILTER_KEY_MAX_LENGTH:
        return canonical
    return f"sha256:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"


def _chunked_strings(values: set[str], size: int) -> list[list[str]]:
    items = list(values)
    return [items[index : index + size] for index in range(0, len(items), size)]


def _chunked_uuids(values: set[uuid.UUID], size: int) -> list[list[uuid.UUID]]:
    items = list(values)
    return [items[index : index + size] for index in range(0, len(items), size)]


def _chunked_relationship_keys(
    values: set[tuple[uuid.UUID, uuid.UUID, str]],
    size: int,
) -> list[list[tuple[uuid.UUID, uuid.UUID, str]]]:
    items = list(values)
    return [items[index : index + size] for index in range(0, len(items), size)]


def _dedupe_latest_per_identity(
    rows: RowSource,
    *,
    identity_columns: list[str],
    recency_column: str | None,
    prefer_last: bool = False,
    preserve_invalid_rows: bool = False,
    preserve_source_values: bool = False,
) -> RowSource:
    """Reduce rows to one row per identity tuple.

    The choice is made over the identity and recency columns alone, so the
    scan decodes those few columns instead of every row; only the chosen
    representatives are then read in full. The result keeps the order in
    which each identity was first seen, except source-backed row-per-entity
    selection, which streams winners in physical source order. Relationship
    resolution and resume cursors address the selected order consistently.
    """
    from backend.modules.ontology.tabular_mapping.materialization.native_selection import (
        native_latest_row_source,
    )
    from backend.modules.ontology.tabular_mapping.materialization.spillable_source import (
        ensure_spillable_source,
    )

    rows = ensure_spillable_source(
        rows,
        [*identity_columns, *([recency_column] if recency_column else [])],
        stage_name="native_latest",
    )
    native = native_latest_row_source(
        rows,
        identity_columns=identity_columns,
        recency_column=recency_column,
        prefer_last=prefer_last,
        preserve_invalid_rows=preserve_invalid_rows,
        preserve_source_values=preserve_source_values,
    )
    if native is not None:
        return native

    # A source with declared columns is adapted above, so reaching this point
    # means the native reducer refused capacity. Do not retain an
    # identity-sized Python map as a correctness-preserving escape hatch.
    raise RuntimeError(
        "native latest-row reduction returned no spill-backed source; "
        "refusing an unbounded Python fallback"
    )
