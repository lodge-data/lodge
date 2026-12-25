"""Spill-backed scalar time-series reductions for large mappings."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, Protocol

from backend.modules.ontology.tabular_mapping.common import MappingValidation, _json_safe
from backend.modules.ontology.tabular_mapping.materialization.keys import _safe_row_key
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionCapacityError,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.materialization.native_store import (
        NativeReductionStore,
    )

PREPARED_TIME_SERIES_SHADOWS = "__lodge_prepared_time_series_shadows_v1"


class TimeSeriesShadowLookup(Protocol):
    def prefetch(self, row_keys: set[str]) -> None: ...
    def get(self, row_key: str) -> dict[str, Any] | None: ...
    def release_window(self) -> None: ...
    def close(self) -> None: ...


def release_entity_phase_sources(
    rows: RowSource,
    relationship_rows: RowSource | None,
    shadows: TimeSeriesShadowLookup | None,
) -> None:
    """Release completed entity reductions before reserving relationship scratch."""
    if shadows is not None:
        shadows.close()
    if rows is not relationship_rows and (
        rows.native_store is None
        or relationship_rows is None
        or rows.native_store is not relationship_rows.native_store
    ):
        rows.close()


class InMemoryTimeSeriesShadowLookup:
    def __init__(self, values: dict[str, dict[str, Any]]) -> None:
        self._values = values

    def prefetch(self, row_keys: set[str]) -> None:
        del row_keys

    def get(self, row_key: str) -> dict[str, Any] | None:
        return self._values.get(row_key)

    def release_window(self) -> None:
        return

    def close(self) -> None:
        self._values.clear()


def build_time_series_shadow_lookup(
    *,
    time_series_properties: Sequence[dict[str, Any]],
    rows: RowSource,
    identity_columns: Sequence[str],
    row_key_for: Callable[[dict[str, Any]], str | None],
    spill: bool,
    native_store: NativeReductionStore | None = None,
    progress_callback: ProgressCallback | None = None,
) -> TimeSeriesShadowLookup:
    del spill  # All production reductions are spill-backed, including small runs.
    if time_series_properties:
        source_columns = list(
            dict.fromkeys(
                [
                    *identity_columns,
                    *(str(prop["value_column"]) for prop in time_series_properties),
                    *(str(prop["timestamp_column"]) for prop in time_series_properties),
                ]
            )
        )
        try:
            from .spillable_source import ensure_spillable_source
            from .time_series_shadow_native import NativeTimeSeriesShadowLookup

            spillable = ensure_spillable_source(
                rows,
                columns=source_columns,
                stage_name="native_time_series_shadow",
            )
            with spillable.progress_scope(progress_callback) as progress:
                progress("preparing_time_series_values", 0, None)
                return NativeTimeSeriesShadowLookup(
                    time_series_properties=time_series_properties,
                    rows=spillable,
                    identity_columns=identity_columns,
                    row_key_for=row_key_for,
                    store=native_store,
                    progress_callback=progress,
                )
        except NativeReductionCapacityError as exc:
            rows.record_event("runtime.time_series_shadow_capacity_failure", items=1)
            raise NativeReductionCapacityError(
                "time-series shadow reduction exceeded bounded native capacity; "
                f"refusing an unbounded Python fallback: {exc}",
                **exc.diagnostics,
            ) from exc
    return InMemoryTimeSeriesShadowLookup({})


def build_recorded_time_series_shadow_lookup(
    *,
    time_series_properties: Sequence[dict[str, Any]],
    rows: RowSource,
    identity_columns: Sequence[str],
    row_key_for: Callable[[dict[str, Any]], str | None],
    native_store: NativeReductionStore | None = None,
    progress_callback: ProgressCallback | None = None,
) -> TimeSeriesShadowLookup:
    started = start_stage()
    lookup = build_time_series_shadow_lookup(
        time_series_properties=time_series_properties,
        rows=rows,
        identity_columns=identity_columns,
        row_key_for=row_key_for,
        spill=True,
        native_store=native_store,
        progress_callback=progress_callback,
    )
    rows.record_runtime("time_series_shadow_values", started, items=rows.count)
    return lookup


def time_series_shadow_lookup_for_rows(
    *,
    time_series_properties: Sequence[dict[str, Any]],
    prepared_rows: RowSource,
    source_rows: RowSource,
    identity_columns: Sequence[str],
    row_key_for: Callable[[dict[str, Any]], str | None],
    native_store: NativeReductionStore | None = None,
    progress_callback: ProgressCallback | None = None,
) -> TimeSeriesShadowLookup | None:
    """Return a transient lookup only when durable prepared rows do not contain it."""

    if not time_series_properties:
        return None
    if prepared_rows.trusted_prepared_time_series_shadows:
        prepared_rows.record_event(
            "runtime.time_series_shadow_prepared_reuse", items=prepared_rows.count
        )
        return None
    if prepared_rows.count == 0:
        return InMemoryTimeSeriesShadowLookup({})
    return build_recorded_time_series_shadow_lookup(
        time_series_properties=time_series_properties,
        rows=source_rows,
        identity_columns=identity_columns,
        row_key_for=row_key_for,
        native_store=native_store,
        progress_callback=progress_callback,
    )


def embed_time_series_shadows(
    rows: list[dict[str, Any]],
    *,
    datatable_id: uuid.UUID,
    validation: MappingValidation,
    lookup: TimeSeriesShadowLookup,
) -> list[dict[str, Any]]:
    """Copy one exact folded shadow map into each durable prepared-row payload."""

    row_keys = [
        _safe_row_key(datatable_id=datatable_id, validation=validation, row=row) for row in rows
    ]
    lookup.prefetch({row_key for row_key in row_keys if row_key is not None})
    try:
        return [
            {
                **row,
                PREPARED_TIME_SERIES_SHADOWS: (
                    _json_safe(lookup.get(row_key) or {}) if row_key is not None else {}
                ),
            }
            for row, row_key in zip(rows, row_keys, strict=True)
        ]
    finally:
        lookup.release_window()


def time_series_shadows_for_row(
    row: dict[str, Any],
    *,
    row_key: str,
    lookup: TimeSeriesShadowLookup | None,
    trust_prepared: bool,
) -> dict[str, Any]:
    if trust_prepared:
        if PREPARED_TIME_SERIES_SHADOWS not in row:
            raise RuntimeError("durable prepared time-series shadows are missing")
        embedded = row[PREPARED_TIME_SERIES_SHADOWS]
        if not isinstance(embedded, dict):
            raise RuntimeError("durable prepared time-series shadows must be an object")
        return embedded
    return (lookup.get(row_key) or {}) if lookup is not None else {}


__all__ = [
    "PREPARED_TIME_SERIES_SHADOWS",
    "TimeSeriesShadowLookup",
    "build_recorded_time_series_shadow_lookup",
    "build_time_series_shadow_lookup",
    "embed_time_series_shadows",
    "time_series_shadow_lookup_for_rows",
    "time_series_shadows_for_row",
]
