"""Identity aggregation for repeated, non-temporal tabular rows."""

from __future__ import annotations

import json
from typing import Any

from backend.modules.ontology.tabular_mapping.common import (
    MappingValidationError,
    _json_safe,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _identity_values
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionCapacityError,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource

AGGREGATE_CONFLICT_COLUMNS = "__lodge_aggregate_conflict_columns"
AGGREGATE_OBSERVED_VALUES = "__lodge_aggregate_observed_values"


def aggregate_rows_per_identity(
    rows: RowSource | list[dict[str, Any]],
    *,
    identity_columns: list[str],
    allow_blank_identity_values: bool,
    preserve_first_columns: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Return one conservative canonical row per identity.

    A value is retained only when every non-blank observation agrees. Conflicts
    are omitted from the canonical snapshot and named in internal metadata;
    the source DataTable remains the complete row-level evidence. Relationship
    projection deliberately runs over the original row stream, not this
    summary, so repeated foreign keys become distinct edges instead of being
    discarded with an arbitrary representative row.
    """

    preserve_first = preserve_first_columns or set()
    aggregated: dict[tuple[Any, ...], dict[str, Any]] = {}
    conflicts: dict[tuple[Any, ...], set[str]] = {}
    observed_values: dict[tuple[Any, ...], dict[str, list[Any]]] = {}
    # Distinct-value detection is O(1) per observation: a list membership
    # test made a high-cardinality conflicted column O(K^2) over K values.
    seen_values: dict[tuple[Any, ...], dict[str, set[str]]] = {}
    for row in rows:
        try:
            identity_values = _identity_values(
                row,
                identity_columns,
                allow_blank_values=allow_blank_identity_values,
            )
        except MappingValidationError:
            # The materialization loop records invalid rows with its normal
            # bounded failure sample. Do not turn one bad row into a run-level
            # aggregation failure here.
            continue
        identity = tuple(identity_values[column] for column in identity_columns)
        canonical = aggregated.get(identity)
        if canonical is None:
            aggregated[identity] = dict(row)
            conflicts[identity] = set()
            observed_values[identity] = {}
            seen_values[identity] = {}
            continue
        identity_conflicts = conflicts[identity]
        for column, raw_value in row.items():
            if column in identity_columns:
                continue
            value = _json_safe(raw_value)
            if value in (None, ""):
                continue
            if column in identity_conflicts:
                _append_distinct(
                    observed_values[identity][column], seen_values[identity][column], value
                )
                continue
            prior = _json_safe(canonical.get(column))
            if prior in (None, ""):
                canonical[column] = raw_value
            elif prior != value:
                values = observed_values[identity].setdefault(column, [])
                seen = seen_values[identity].setdefault(column, set())
                _append_distinct(values, seen, prior)
                _append_distinct(values, seen, value)
                if column not in preserve_first:
                    canonical[column] = None
                identity_conflicts.add(column)

    for identity, row in aggregated.items():
        row[AGGREGATE_CONFLICT_COLUMNS] = sorted(conflicts[identity])
        row[AGGREGATE_OBSERVED_VALUES] = observed_values[identity]
    return list(aggregated.values())


def aggregate_row_source(
    rows: RowSource,
    *,
    identity_columns: list[str],
    allow_blank_identity_values: bool,
    preserve_first_columns: set[str] | None = None,
) -> RowSource:
    """Prepare aggregate rows natively when the source remains Arrow-backed."""

    from backend.modules.ontology.tabular_mapping.materialization.native_aggregate import (
        native_aggregate_row_source,
    )
    from backend.modules.ontology.tabular_mapping.materialization.spillable_source import (
        ensure_spillable_source,
    )

    rows = ensure_spillable_source(
        rows,
        rows.columns or identity_columns,
        stage_name="native_aggregate",
    )
    try:
        native = native_aggregate_row_source(
            rows,
            identity_columns=identity_columns,
            allow_blank_identity_values=allow_blank_identity_values,
            preserve_first_columns=preserve_first_columns or set(),
        )
    except NativeReductionCapacityError as exc:
        rows.record_event("runtime.native_aggregate_capacity_failure", items=1)
        raise NativeReductionCapacityError(
            "aggregate reduction exceeded bounded native capacity; "
            "refusing an unbounded Python fallback"
        ) from exc
    if native is not None:
        return native
    raise NativeReductionCapacityError(
        "aggregate reduction has no spill-backed reader; "
        "refusing an unbounded Python fallback"
    )


def _append_distinct(values: list[Any], seen: set[str], value: Any) -> None:
    key = json.dumps(value, sort_keys=True, default=str)
    if key in seen:
        return
    seen.add(key)
    values.append(value)


__all__ = [
    "AGGREGATE_CONFLICT_COLUMNS",
    "AGGREGATE_OBSERVED_VALUES",
    "aggregate_row_source",
    "aggregate_rows_per_identity",
]
