"""Scalar shadows of a mapping's time-series properties.

The timeline is the temporal truth; these are the scalar shadows that make a
time-series property behave like any other property everywhere a single value
is expected -- the typed sidecar, facets and property filters, colour-by,
geo bindings. Computed from the FULL row set (the entity projection only sees
one representative row per identity), value-at-max-timestamp per property,
independently per property because each may bind its own timestamp column.
"""

from __future__ import annotations

import math
from collections import OrderedDict
from datetime import date, datetime
from typing import Any, Callable, Mapping, Sequence

from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource

_SHADOW_CACHE_ENTRIES = 4_096
_PROBE_EVERY_ROWS = 5_000


def _order_key(stamp: Any) -> tuple[int, float, str]:
    """Total order over the timestamp shapes tabular sources actually hold.

    Numbers (bare years) sort among themselves, then dates/datetimes, then
    everything else as text -- mixed-type columns must not raise mid-scan.
    """

    if isinstance(stamp, bool):
        return (-1, 0.0, str(stamp))
    if isinstance(stamp, (int, float)):
        return (0, float(stamp), "")
    if isinstance(stamp, datetime):
        return (1, stamp.timestamp(), "")
    if isinstance(stamp, date):
        return (1, datetime(stamp.year, stamp.month, stamp.day).timestamp(), "")
    text = str(stamp).strip()
    try:
        return (1, datetime.fromisoformat(text).timestamp(), "")
    except ValueError:
        pass
    if text.isdigit():
        return (0, float(text), "")
    # Unparseable stamps ("N/A", "TBD") rank BELOW every real one: junk must
    # lose the latest-value race, never win it. Text tiebreak keeps the order
    # total and deterministic.
    return (-1, 0.0, text)


def _number(value: Any) -> float | None:
    """A finite float, or None for anything that must not enter a reduction."""

    if isinstance(value, bool):
        return None
    try:
        number = float(value) if isinstance(value, (int, float)) else float(str(value).strip())
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


class _Shadow:
    """One property's reduction over the rows of one identity."""

    __slots__ = ("function", "key", "value", "total", "count")

    def __init__(self, function: str) -> None:
        self.function = function
        self.key: tuple[int, float, str] | None = None
        self.value: Any = None
        self.total = 0.0
        self.count = 0

    def observe(self, key: tuple[int, float, str], value: Any) -> None:
        function = self.function
        if function == "latest":
            if self.key is None or key >= self.key:
                self.key, self.value = key, value
            return
        if function == "first":
            if self.key is None or key < self.key:
                self.key, self.value = key, value
            return
        if function == "count":
            self.count += 1
            return
        number = _number(value)
        if number is None:
            return
        self.count += 1
        if function in ("sum", "mean"):
            self.total += number
        elif function == "min":
            self.value = number if self.value is None else min(self.value, number)
        elif function == "max":
            self.value = number if self.value is None else max(self.value, number)

    def result(self) -> Any:
        function = self.function
        if function in ("latest", "first"):
            return self.value
        if function == "count":
            return self.count
        if self.count == 0:
            return None
        if function == "sum":
            return self.total
        if function == "mean":
            return self.total / self.count
        return self.value


def time_series_shadow_values(
    *,
    time_series_properties: Sequence[Mapping[str, Any]],
    rows: RowSource,
    identity_columns: Sequence[str],
    row_key_for: Callable[[dict[str, Any]], str | None],
) -> dict[str, dict[str, Any]]:
    """``row_key -> {property: shadow value}`` over the full row set.

    Each property's ``shadow`` names the reduction: ``latest`` (the default)
    keeps the value at the newest timestamp, ``first`` the oldest, and
    ``mean`` / ``sum`` / ``min`` / ``max`` / ``count`` fold every
    observation, so a per-game stats table can carry a player's averages on
    the entity while the pointer ref still exposes every game.

    ``row_key_for`` maps the identity columns of one raw row (as a dict) to
    the row key the entity projection will use (or ``None`` for a row that
    cannot identify an entity, which is skipped exactly as the projection
    skips it). Rows with an empty value or an empty timestamp for a property
    contribute nothing to that property. ``latest`` ties keep the LATER row,
    deliberately: the shadow prefers the freshest write, unlike the
    representative-row dedupe which keeps the first row on a tie.

    The scan decodes only the identity, value and timestamp columns. Row keys
    are memoized on the identity tuple -- hashing every raw row would be
    millions of sha256 calls to produce a few thousand distinct keys -- and
    timestamp order keys per distinct (type, stamp), so a text date is parsed
    once per distinct value rather than once per row. Reductions still run
    per row in source order: ``sum``/``mean`` accumulate floats in that order,
    and a vectorized sum would not reproduce them bit for bit.
    """

    if not time_series_properties:
        return {}
    specs = [
        (
            str(spec["property"]),
            str(spec["value_column"]),
            str(spec["timestamp_column"]),
            str(spec.get("shadow") or "latest"),
        )
        for spec in time_series_properties
    ]
    identity = list(identity_columns)
    width = len(identity)
    columns = [*identity]
    slots: list[tuple[str, int, int, str]] = []
    for prop, value_column, timestamp_column, function in specs:
        slots.append(
            (prop, _slot(columns, value_column), _slot(columns, timestamp_column), function)
        )
    # These are locality caches, not state required for correctness.  Cap
    # them: a source with one identity/timestamp per row must not retain a
    # second run-wide copy of its cardinality just to avoid recomputing keys.
    row_keys: OrderedDict[tuple[Any, ...], str | None] = OrderedDict()
    order_keys: OrderedDict[tuple[type, Any], tuple[int, float, str]] = OrderedDict()
    shadows: dict[str, dict[str, _Shadow]] = {}
    for row_index, values in enumerate(rows.iter_columns(columns)):
        if row_index % _PROBE_EVERY_ROWS == 0:
            rows.probe()
        ident = values[:width]
        try:
            row_key = row_keys.pop(ident)
            row_keys[ident] = row_key
        except TypeError:
            row_key = row_key_for(dict(zip(identity, ident)))
        except KeyError:
            row_key = row_key_for(dict(zip(identity, ident)))
            row_keys[ident] = row_key
            if len(row_keys) > _SHADOW_CACHE_ENTRIES:
                row_keys.popitem(last=False)
        if row_key is None:
            continue
        for prop, value_slot, stamp_slot, function in slots:
            value = values[value_slot]
            if value in (None, ""):
                continue
            stamp = values[stamp_slot]
            if stamp in (None, ""):
                continue
            try:
                cache_key = (type(stamp), stamp)
                key = order_keys.pop(cache_key)
                order_keys[cache_key] = key
            except TypeError:
                key = _order_key(stamp)
            except KeyError:
                cache_key = (type(stamp), stamp)
                key = _order_key(stamp)
                order_keys[cache_key] = key
                if len(order_keys) > _SHADOW_CACHE_ENTRIES:
                    order_keys.popitem(last=False)
            slot = shadows.setdefault(row_key, {})
            shadow = slot.get(prop)
            if shadow is None:
                shadow = slot[prop] = _Shadow(function)
            shadow.observe(key, value)
    return {
        row_key: {
            prop: value
            for prop, value in ((prop, shadow.result()) for prop, shadow in props.items())
            if value is not None
        }
        for row_key, props in shadows.items()
    }


def _slot(columns: list[str], column: str) -> int:
    """Index of ``column`` in the scan, appending it on first use."""
    if column not in columns:
        columns.append(column)
    return columns.index(column)


__all__ = ["time_series_shadow_values"]
