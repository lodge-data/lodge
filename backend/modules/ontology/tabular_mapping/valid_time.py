"""Valid-time interval binding for tabular relationship mappings.

A relationship mapping may name ``valid_from_column`` / ``valid_to_column``:
source-row columns whose values bound the window in which the relationship
held in the world. Cell values are accepted in the shapes tabular sources
actually contain:

- ISO dates (``2023-01-15``) and ISO datetimes (``2023-01-15T12:00:00Z``)
- bare years (``2023`` as int or string), the common shape of season/vintage
  columns: a year expands to the start of the year on the ``from`` edge and
  the end of the year on the ``to`` edge, so ``valid_from_column = season`` and
  ``valid_to_column = season`` cover exactly that year
- empty / NULL cells, which leave that side unbounded

A bound may instead be a constant the mapping declares, ``valid_from_date`` /
``valid_to_date``, in the same shapes. It applies to every relationship the
mapping materializes: a roster table with no date column says "valid from
2025-08-01" once instead of patching each link. Each bound names a column or a
constant, never both. The constant stays in the mapping config, the only place
it came from: it is never written into a source row or a deferred row payload,
so evidence that cites the row still describes only what the row held, and the
edge's ``_tabular.mapping_id`` names the mapping that declared the date.

Anything else raises :class:`MappingValidationError` naming the column and the
offending value -- a malformed date is a data problem the operator must see,
never a silently-timeless edge.

This module owns bare-year semantics for valid time. The query side
(``query_ontology`` ``as_of``) probes a year via :func:`year_probe_instant`,
which is correct *because* the write side expands years to full calendar
years -- if the expansion here ever changes (e.g. seasons spanning calendar
years), the probe must move with it, which is why both live in this file.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Literal

from backend.core.utils.datetime import parse_iso_instant, to_aware_utc
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    MappingValidationError,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError

# Per edge, the column key and the fixed-date key that may bind it. The flat
# tuples below derive from this one table.
VALID_TIME_BOUND_KEYS: dict[Literal["from", "to"], tuple[str, str]] = {
    "from": ("valid_from_column", "valid_from_date"),
    "to": ("valid_to_column", "valid_to_date"),
}
VALID_TIME_MAPPING_KEYS = tuple(column for column, _ in VALID_TIME_BOUND_KEYS.values())
VALID_TIME_CONSTANT_KEYS = tuple(constant for _, constant in VALID_TIME_BOUND_KEYS.values())
VALID_TIME_KEYS = (*VALID_TIME_MAPPING_KEYS, *VALID_TIME_CONSTANT_KEYS)

# Plausibility window for bare-year cells. A "year" outside this range is far
# more likely a stray numeric code than a date, and expanding it would
# silently mint a nonsense interval.
_YEAR_MIN, _YEAR_MAX = 1000, 3000


def _day_bound(d: date, edge: Literal["from", "to"]) -> datetime:
    """Expand a date to the start ("from") or end ("to") of that day, UTC."""
    if edge == "from":
        return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    return datetime(d.year, d.month, d.day, 23, 59, 59, 999999, tzinfo=timezone.utc)


def _year_bound(year: int, *, edge: Literal["from", "to"], label: str) -> datetime:
    if not _YEAR_MIN <= year <= _YEAR_MAX:
        raise RowDataError(
            f"{label}: {year} is outside the plausible year range [{_YEAR_MIN}, {_YEAR_MAX}]."
        )
    return _day_bound(date(year, 1, 1) if edge == "from" else date(year, 12, 31), edge)


# The mid-year probe convention, exported so backend surfaces that render a
# bare year as an instant (query as-of, the time-series SQL year expansion)
# derive from ONE definition and cannot drift from the year window
# ``_year_bound`` produces. One necessary mirror exists outside this module:
# frontend NetworkTimelineScrubber.tsx (Date.UTC(year, 6, 1) - JS months are
# 0-based) - change both together.
YEAR_PROBE_MONTH = 7
YEAR_PROBE_DAY = 1


def year_probe_instant(year: int) -> datetime:
    """An instant guaranteed to fall inside this module's year expansion.

    Used by as-of query surfaces when the caller supplies a bare year:
    mid-year lands inside the [Jan 1, Dec 31] window ``_year_bound`` produces
    for the same year regardless of which edge convention stamped it.
    """
    return datetime(year, YEAR_PROBE_MONTH, YEAR_PROBE_DAY, tzinfo=timezone.utc)


def parse_valid_time_cell(
    value: Any,
    *,
    edge: Literal["from", "to"],
    label: str,
) -> datetime | None:
    """Parse one source cell into an interval bound, or None when empty."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_aware_utc(value)
    if isinstance(value, date):
        return _day_bound(value, edge)
    if isinstance(value, bool):
        raise RowDataError(f"{label}: boolean {value!r} is not a date or year.")
    if isinstance(value, int):
        return _year_bound(value, edge=edge, label=label)
    if isinstance(value, float):
        if not value.is_integer():
            raise RowDataError(f"{label}: {value!r} is not a date or year.")
        return _year_bound(int(value), edge=edge, label=label)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.isdigit() and len(text) == 4:
            return _year_bound(int(text), edge=edge, label=label)
        if len(text) == 10:
            # Any 10-character string fromisoformat accepts is a bare
            # YYYY-MM-DD date: give the "to" edge end-of-day so a single
            # date column used for both bounds covers the whole day.
            try:
                return _day_bound(date.fromisoformat(text), edge)
            except ValueError as exc:
                raise RowDataError(
                    f"{label}: {text!r} is not an ISO date, ISO datetime, or 4-digit year."
                ) from exc
        try:
            return parse_iso_instant(text)
        except ValueError as exc:
            raise RowDataError(
                f"{label}: {text!r} is not an ISO date, ISO datetime, or 4-digit year."
            ) from exc
    raise RowDataError(f"{label}: value of type {type(value).__name__} is not a date or year.")


def valid_time_key_set(value: Any) -> bool:
    """Whether a valid-time mapping key holds a value (the one blank rule)."""
    return value not in (None, "")


def relationship_declares_interval(rel: dict[str, Any]) -> bool:
    """Whether a mapping entry binds either bound to a column or a fixed date."""
    return any(valid_time_key_set(rel.get(key)) for key in VALID_TIME_KEYS)


def relationship_interval_columns(rel: dict[str, Any]) -> list[str]:
    """The source columns a mapping entry's interval reads (fixed dates read none)."""
    return [str(rel[key]) for key in VALID_TIME_MAPPING_KEYS if valid_time_key_set(rel.get(key))]


def relationship_interval_signature(rel: dict[str, Any]) -> tuple[Any, ...]:
    """Everything that decides an entry's interval: equal signatures, equal intervals."""
    return (rel.get("valid_time_mode"), *(rel.get(key) for key in VALID_TIME_KEYS))


def parse_valid_time_constant(value: Any, *, edge: Literal["from", "to"], label: str) -> datetime:
    """Parse a fixed date a mapping declares; a bad one is a mapping error, not a row's."""
    if not isinstance(value, str):
        raise MappingValidationError(
            f'{label} must be a date string such as "2025-08-01", an ISO datetime, '
            "or a 4-digit year."
        )
    try:
        bound = parse_valid_time_cell(value, edge=edge, label=label)
    except RowDataError as exc:
        raise MappingValidationError(str(exc)) from exc
    if bound is None:
        raise MappingValidationError(f"{label} is blank.")
    return bound


def mapping_valid_time_constant(
    rel: dict[str, Any], edge: Literal["from", "to"]
) -> datetime | None:
    """The bound a mapping entry declares as a fixed date, or None."""
    key = VALID_TIME_BOUND_KEYS[edge][1]
    value = rel.get(key)
    if not valid_time_key_set(value):
        return None
    return parse_valid_time_constant(value, edge=edge, label=key)


def relationship_valid_interval(
    rel: dict[str, Any],
    source_row: dict[str, Any],
    *,
    idx_label: str,
) -> tuple[datetime | None, datetime | None]:
    """Resolve a mapping entry's valid interval from one source row."""
    if rel.get("valid_time_mode") == "undated":
        return None, None
    valid_from = _bound_from_row(rel, source_row, "from", idx_label)
    valid_to = _bound_from_row(rel, source_row, "to", idx_label)
    if valid_from is not None and valid_to is not None and valid_from > valid_to:
        raise RowDataError(
            f"{idx_label}: valid_from {valid_from.isoformat()} is after "
            f"valid_to {valid_to.isoformat()}."
        )
    return valid_from, valid_to


def _bound_from_row(
    rel: dict[str, Any],
    source_row: dict[str, Any],
    edge: Literal["from", "to"],
    idx_label: str,
) -> datetime | None:
    constant = mapping_valid_time_constant(rel, edge)
    if constant is not None:
        return constant
    key = VALID_TIME_BOUND_KEYS[edge][0]
    column = rel.get(key)
    if not valid_time_key_set(column):
        return None
    if not isinstance(column, str):
        raise RowDataError(f"{idx_label}: {key} must name a source column.")
    return parse_valid_time_cell(
        source_row.get(column),
        edge=edge,
        label=f"{idx_label}.{key} ({column})",
    )


def relationship_edge_interval(
    rel: dict[str, Any],
    validation: MappingValidation,
    source_row: dict[str, Any],
    *,
    join_interval: tuple[Any, Any] | None = None,
) -> tuple[Any, Any]:
    """The valid interval the edge one source row names carries.

    Join-form fact instances live on the join rows, so a resolved join
    interval wins over anything the source row says. Otherwise the mapping's
    declared bounds apply, then a time-series row's observation instant.
    """
    if rel.get("valid_time_mode") == "undated":
        return None, None
    if join_interval is not None:
        return join_interval
    if relationship_declares_interval(rel):
        return relationship_valid_interval(
            rel,
            source_row,
            idx_label=f"relationship_mappings ({rel['relationship_type']})",
        )
    if validation.time_series_timestamp_column is not None:
        return time_series_edge_interval(validation, source_row)
    return None, None


def time_series_edge_interval(
    validation: MappingValidation,
    source_row: dict[str, Any],
) -> tuple[datetime | None, datetime | None]:
    """Date an edge from a time-series row by its observation timestamp.

    A time-series row is one dated observation, so the edge it names is an
    INSTANT: both bounds are the same stamp. Repeated observations of the same
    edge still widen it, because the bundle merge folds them with LEAST and
    GREATEST -- a player seen in two games spans both dates, while a player
    seen once occupies the one date it happened.

    Both bounds come from the ``from`` edge deliberately. ``parse_valid_time_cell``
    expands a bare ``YYYY-MM-DD`` to end-of-day on the ``to`` edge, which is
    right when a mapping points both interval columns at one date and means
    "all of that day". It is wrong here: it turned every game appearance into a
    one-day range, and a range is not an instant, so downstream readers that
    ask "is this a moment or a stint" answered stint for every game and drew
    them as bars.

    A cell that is not a date (``TBD`` for an unplayed game) leaves the edge
    undated, matching how the latest-value fold ranks such stamps below every
    real one instead of failing the row.
    """

    column = validation.time_series_timestamp_column
    if column is None:
        return None, None
    observed = source_row.get(column)
    label = f"time_series_properties ({column})"
    try:
        instant = parse_valid_time_cell(observed, edge="from", label=label)
    except RowDataError:
        return None, None
    return instant, instant
