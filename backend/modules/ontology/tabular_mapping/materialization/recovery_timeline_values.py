"""Bounded value fingerprints for comparing source rows with packed timelines."""

import hashlib
import json
import math
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from numpy.typing import NDArray

_VALUE_TYPES = frozenset({"number", "string", "boolean"})
_MAX_PROPERTIES = 1024
_MAX_CELLS = 1_000_000
_MAX_TEXT_CHARACTERS = 8 * 1024 * 1024


def _source_cache_value(value: Any, value_type: str) -> Any:
    """The value written into a numeric, string or boolean packed observation."""
    if value_type == "number":
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return None if number != number else number
    if value_type not in {"string", "boolean"}:
        raise ValueError("Unsupported timeline value normalization")
    if value is None or (isinstance(value, float) and value != value):
        return None
    return bool(value) if value_type == "boolean" else str(value)


def timeline_row_digests(
    columns: Sequence[Sequence[Any]],
    value_types: Sequence[str],
    *,
    source_values: bool,
    check_cancel: Callable[[], None],
) -> list[bytes]:
    """Fingerprint aligned values; callers must separately verify identity and row order.

    Source values follow the normal cache writer's conversions. Cached values
    are already typed and must not be repaired by those conversions: a stored
    NaN cannot masquerade as a source NULL. Property definitions and timestamp
    order belong to the enclosing proof, not these per-row value fingerprints.
    """
    check_cancel()
    if (
        not 0 < len(columns) <= _MAX_PROPERTIES
        or len(columns) != len(value_types)
        or any(kind not in _VALUE_TYPES for kind in value_types)
    ):
        raise ValueError("Timeline proof requires aligned supported value definitions")
    rows = len(columns[0])
    if rows * len(columns) > _MAX_CELLS or any(len(column) != rows for column in columns):
        raise ValueError("Timeline proof values are misaligned or exceed the cell bound")
    normalized: list[Sequence[Any] | NDArray[np.float64]] = []
    text_characters = 0
    for column, kind in zip(columns, value_types, strict=True):
        check_cancel()
        if source_values and kind == "number":
            try:
                numeric = np.asarray(column)
            except (TypeError, ValueError):
                numeric = None
            if numeric is not None and numeric.ndim == 1 and numeric.dtype.kind in "biuf":
                normalized.append(numeric.astype(np.float64))
                continue
        values = []
        expected = {"number": float, "boolean": bool, "string": str}[kind]
        for value in column:
            if source_values:
                value = _source_cache_value(value, kind)
            elif value is not None:
                if type(value) is not expected or (isinstance(value, float) and math.isnan(value)):
                    raise ValueError("Stored timeline values violate their typed cache contract")
            if isinstance(value, str):
                text_characters += len(value)
                if text_characters > _MAX_TEXT_CHARACTERS:
                    raise ValueError("Timeline proof values exceed the text bound")
            values.append(value)
        normalized.append(values)
    return _digest_rows(normalized, value_types, rows, check_cancel)


def _digest_rows(columns, value_types, rows, check_cancel):
    # These digests live only in the temporary recovery spool; persisted cache
    # definition fingerprints and materialization hashes are not changed.
    # Include type order before separating numeric and other lanes so different
    # interleavings cannot collide. Big-endian doubles preserve signed zero and
    # infinities; an independent null mask distinguishes NULL from numeric zero.
    numeric = [
        column for column, kind in zip(columns, value_types, strict=True) if kind == "number"
    ]
    other = [column for column, kind in zip(columns, value_types, strict=True) if kind != "number"]
    numbers = (
        np.asarray(numeric, dtype=">f8").T.copy() if numeric else np.empty((rows, 0), dtype=">f8")
    )
    missing = np.isnan(numbers)
    numbers[missing] = 0.0
    masks = np.packbits(missing, axis=1, bitorder="little")
    prefix = (
        b"timeline-values-v2\0" + hashlib.sha256(",".join(value_types).encode("ascii")).digest()
    )
    result = []
    for index in range(rows):
        if index % 128 == 0:
            check_cancel()
        remainder = json.dumps(
            [column[index] for column in other], ensure_ascii=True, separators=(",", ":")
        ).encode("ascii")
        payload = prefix + masks[index].tobytes() + numbers[index].tobytes() + remainder
        result.append(hashlib.sha256(payload).digest())
    check_cancel()
    return result


def matrix_observations(matrix, definitions, *, check_cancel):
    """Validate every typed matrix cell before exposing ordered observation digests.

    The enclosing database verifier must lock and bind the row to its source,
    transaction, entity and current definition revision. This only checks the
    packed representation, including NULLs in unused type lanes.
    """
    check_cancel()
    definitions = sorted(definitions, key=lambda item: item.property_name)
    names = [item.property_name for item in definitions]
    kinds = [item.value_type for item in definitions]
    if (
        not 0 < len(definitions) <= _MAX_PROPERTIES
        or len(set(names)) != len(names)
        or len({item.timestamp_column for item in definitions}) != 1
        or any(kind not in _VALUE_TYPES for kind in kinds)
        or matrix.property_names != names
        or matrix.value_types != kinds
        or matrix.timestamp_column != definitions[0].timestamp_column
        or not isinstance(matrix.observed_at, list)
        or not 0 < len(matrix.observed_at)
        or len(matrix.observed_at) * len(definitions) > _MAX_CELLS
    ):
        raise ValueError("Stored timeline matrix does not match its value definitions")
    count = len(matrix.observed_at)
    columns = []
    for kind in ("number", "string", "boolean", "datetime"):
        check_cancel()
        values = getattr(matrix, "value_" + kind)
        if not isinstance(values, list) or len(values) != len(definitions):
            raise ValueError("Stored timeline matrix property dimension is invalid")
        for index, column in enumerate(values):
            check_cancel()
            if not isinstance(column, list) or len(column) != count:
                raise ValueError("Stored timeline matrix observation dimension is invalid")
            if kinds[index] != kind and any(value is not None for value in column):
                raise ValueError("Stored timeline matrix has values in an unused type lane")
    for index, kind in enumerate(kinds):
        columns.append(getattr(matrix, "value_" + kind)[index])
    yield from _ordered_observations(matrix.observed_at, columns, kinds, check_cancel)


def _ordered_observations(timestamps, columns, kinds, check_cancel):
    from datetime import datetime

    from backend.modules.ontology.timeseries.cache_source import _timestamp_micros

    page_rows = min(1024, _MAX_CELLS // len(kinds))
    for offset in range(0, len(timestamps), page_rows):
        check_cancel()
        digests = timeline_row_digests(
            [column[offset : offset + page_rows] for column in columns],
            kinds,
            source_values=False,
            check_cancel=check_cancel,
        )
        for stamp, digest in zip(timestamps[offset : offset + page_rows], digests, strict=True):
            if stamp is not None and (type(stamp) is not datetime or stamp.tzinfo is not None):
                raise ValueError("Stored timeline has an invalid timestamp")
            yield None if stamp is None else int(_timestamp_micros(stamp)), digest
    check_cancel()


def legacy_observations(caches, definitions, *, check_cancel):
    """Compare aligned legacy property arrays; the caller verifies locked ref bindings."""
    check_cancel()
    definitions = sorted(definitions, key=lambda item: item.property_name)
    caches = sorted(caches, key=lambda item: item.property_name)
    if (
        not 0 < len(definitions) <= _MAX_PROPERTIES
        or len(caches) != len(definitions)
        or len({item.property_name for item in definitions}) != len(definitions)
        or len({item.timestamp_column for item in definitions}) != 1
    ):
        raise ValueError("Legacy timeline property coverage is incomplete")
    timestamps = caches[0].observed_at
    if not isinstance(timestamps, list) or not 0 < len(timestamps) * len(caches) <= _MAX_CELLS:
        raise ValueError("Legacy timeline exceeds its observation bound")
    columns, kinds = [], []
    for cache, definition in zip(caches, definitions, strict=True):
        check_cancel()
        kind = definition.value_type
        if (
            kind not in _VALUE_TYPES
            or cache.property_name != definition.property_name
            or cache.value_type != kind
            or cache.observed_at != timestamps
        ):
            raise ValueError("Legacy timeline definitions or timestamps are misaligned")
        for lane in ("number", "string", "boolean", "datetime"):
            values = getattr(cache, "value_" + lane)
            if lane != kind:
                if values is not None:
                    raise ValueError("Legacy timeline has an unexpected typed value lane")
            elif not isinstance(values, list) or len(values) != len(timestamps):
                raise ValueError("Legacy timeline values are misaligned")
        columns.append(getattr(cache, "value_" + kind))
        kinds.append(kind)
    yield from _ordered_observations(timestamps, columns, kinds, check_cancel)
