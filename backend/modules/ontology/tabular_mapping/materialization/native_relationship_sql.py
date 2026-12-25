"""DuckDB expressions for native relationship compilation and parity tests."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Literal

from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionStore,
    quote,
)
from backend.modules.ontology.tabular_mapping.valid_time import (
    VALID_TIME_BOUND_KEYS,
    mapping_valid_time_constant,
    relationship_declares_interval,
)


def join_columns(left: str, right: str, columns: Sequence[str]) -> str:
    return " AND ".join(
        f"{left}.{quote(column)} IS NOT DISTINCT FROM {right}.{quote(column)}" for column in columns
    )


def valid_identity(
    alias: str,
    columns: Sequence[str],
    allow_blank: bool,
    store: NativeReductionStore,
) -> str:
    if allow_blank:
        return "true"
    checks = []
    for column in columns:
        value = f"{alias}.{quote(column)}"
        checks.append(f"{value} IS NOT NULL")
        if store.column_type(column) == "VARCHAR":
            checks.append(f"{value} <> ''")
        if store.column_type(column) in {"FLOAT", "DOUBLE"}:
            checks.append(f"isfinite({value})")
    return " AND ".join(checks) or "true"


def time_series_interval(
    store: NativeReductionStore, validation: MappingValidation
) -> tuple[str, str]:
    column = validation.time_series_timestamp_column
    if column is None:
        return "NULL::TIMESTAMPTZ", "NULL::TIMESTAMPTZ"
    value = f"source.{quote(column)}"
    kind = store.column_type(column)
    if kind == "DATE":
        start = f"cast({value} AS TIMESTAMP) AT TIME ZONE 'UTC'"
        return start, start
    if kind.startswith("TIMESTAMP"):
        instant = (
            f"cast({value} AS TIMESTAMPTZ)"
            if "WITH TIME ZONE" in kind or kind == "TIMESTAMPTZ"
            else f"cast({value} AS TIMESTAMP) AT TIME ZONE 'UTC'"
        )
        return instant, instant
    numeric = {"TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "FLOAT", "DOUBLE"}
    if kind in numeric:
        year = f"try_cast({value} AS INTEGER)"
        valid = f"COALESCE({value} = {year} AND {year} BETWEEN 1000 AND 3000, FALSE)"
        instant = f"CASE WHEN {valid} THEN make_timestamptz({year},1,1,0,0,0,'UTC') END"
        return instant, instant
    if kind != "VARCHAR":
        return "NULL::TIMESTAMPTZ", "NULL::TIMESTAMPTZ"
    stripped = f"trim({value})"
    year = f"try_cast({stripped} AS INTEGER)"
    is_year = f"regexp_full_match({stripped}, '[0-9]{{4}}') AND {year} BETWEEN 1000 AND 3000"
    date_value = f"try_strptime({stripped}, '%Y-%m-%d')"
    is_date = f"length({stripped}) = 10 AND {date_value} IS NOT NULL"
    instant = _text_instant(stripped)
    start = (
        f"CASE WHEN {is_year} THEN make_timestamptz({year},1,1,0,0,0,'UTC') "
        f"WHEN {is_date} THEN cast({date_value} AS TIMESTAMP) AT TIME ZONE 'UTC' "
        f"ELSE {instant} END"
    )
    # Match time_series_edge_interval: one observation is an instant. Only
    # explicitly bound interval columns expand dates/years to their upper edge.
    return start, start


def relationship_interval(
    store: NativeReductionStore,
    validation: MappingValidation,
    relationship: dict[str, object],
) -> tuple[str, str, str]:
    """Return native bounds and a fail-closed invalid-cell predicate."""
    if relationship.get("valid_time_mode") == "undated":
        return "NULL::TIMESTAMPTZ", "NULL::TIMESTAMPTZ", "false"
    if not relationship_declares_interval(relationship):
        start, end = time_series_interval(store, validation)
        return start, end, "false"
    start, start_invalid = _declared_bound(store, relationship, edge="from")
    end, end_invalid = _declared_bound(store, relationship, edge="to")
    # Missing bounds are open-ended, so comparing either bound directly can
    # produce SQL NULL.  Every invalid expression must be total: NULL means
    # an invalid observation, while a missing bound itself is valid.
    invalid = (
        f"COALESCE(({start_invalid}), TRUE) OR COALESCE(({end_invalid}), TRUE) OR "
        f"({start} IS NOT NULL AND {end} IS NOT NULL AND {start} > {end})"
    )
    return start, end, invalid


def _declared_bound(
    store: NativeReductionStore, relationship: dict[str, object], *, edge: Literal["from", "to"]
) -> tuple[str, str]:
    """One bound from the mapping's fixed date, else from its column."""
    constant = mapping_valid_time_constant(relationship, edge)
    if constant is not None:
        # Rendered from the parsed datetime, never from the configured text.
        return f"cast({sql_literal(constant.isoformat())} AS TIMESTAMPTZ)", "false"
    return _valid_time_bound(store, relationship.get(VALID_TIME_BOUND_KEYS[edge][0]), edge=edge)


def _valid_time_bound(store: NativeReductionStore, column: object, *, edge: str) -> tuple[str, str]:
    if not column:
        return "NULL::TIMESTAMPTZ", "false"
    name = str(column)
    value = f"source.{quote(name)}"
    kind = store.column_type(name)
    if kind == "DATE":
        start = f"cast({value} AS TIMESTAMP) AT TIME ZONE 'UTC'"
        bound = start if edge == "from" else f"{start} + INTERVAL 1 DAY - INTERVAL 1 MICROSECOND"
        return bound, "false"
    if kind.startswith("TIMESTAMP"):
        bound = (
            f"cast({value} AS TIMESTAMPTZ)"
            if "WITH TIME ZONE" in kind or kind == "TIMESTAMPTZ"
            else f"cast({value} AS TIMESTAMP) AT TIME ZONE 'UTC'"
        )
        return bound, "false"
    if kind == "BOOLEAN":
        return "NULL::TIMESTAMPTZ", f"{value} IS NOT NULL"
    numeric = {"TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "FLOAT", "DOUBLE"}
    if kind in numeric:
        year = f"try_cast({value} AS INTEGER)"
        valid = f"COALESCE({value} = {year} AND {year} BETWEEN 1000 AND 3000, FALSE)"
        month_day = "1,1,0,0,0" if edge == "from" else "12,31,23,59,59.999999"
        return f"CASE WHEN {valid} THEN make_timestamptz({year},{month_day},'UTC') END", (
            f"{value} IS NOT NULL AND NOT ({valid})"
        )
    if kind != "VARCHAR":
        return "NULL::TIMESTAMPTZ", f"{value} IS NOT NULL"
    stripped = f"trim({value})"
    year = f"try_cast({stripped} AS INTEGER)"
    is_year = (
        f"COALESCE(regexp_full_match({stripped}, '[0-9]{{4}}') "
        f"AND {year} BETWEEN 1000 AND 3000, FALSE)"
    )
    date_value = f"try_strptime({stripped}, '%Y-%m-%d')"
    is_date = f"COALESCE(length({stripped}) = 10 AND {date_value} IS NOT NULL, FALSE)"
    instant = _text_instant(stripped)
    year_bound = "1,1,0,0,0" if edge == "from" else "12,31,23,59,59.999999"
    date_bound = f"cast({date_value} AS TIMESTAMP) AT TIME ZONE 'UTC'"
    if edge == "to":
        date_bound += " + INTERVAL 1 DAY - INTERVAL 1 MICROSECOND"
    bound = (
        f"CASE WHEN {stripped} = '' THEN NULL WHEN {is_year} THEN "
        f"make_timestamptz({year},{year_bound},'UTC') WHEN {is_date} THEN {date_bound} "
        f"ELSE {instant} END"
    )
    invalid = (
        f"COALESCE({value} IS NOT NULL AND {stripped} <> '' AND NOT ({is_year}) "
        f"AND NOT ({is_date}) AND {instant} IS NULL, TRUE)"
    )
    return bound, invalid


def _text_instant(stripped: str) -> str:
    zoned = f"regexp_matches({stripped}, '(Z|[+-][0-9]{{2}}:[0-9]{{2}})$', 'i')"
    return (
        f"CASE WHEN {zoned} THEN try_cast({stripped} AS TIMESTAMPTZ) "
        f"ELSE try_cast({stripped} AS TIMESTAMP) AT TIME ZONE 'UTC' END"
    )


def uuid5_sql(namespace: uuid.UUID, name: str) -> str:
    """Return an exact RFC-4122 UUIDv5 expression over a UTF-8 name."""

    digest = f"sha1(from_hex('{namespace.hex}') || encode({name}))"
    nibble = f"substr({digest},17,1)"
    variant = (
        f"CASE WHEN {nibble} IN ('0','4','8','c') THEN '8' "
        f"WHEN {nibble} IN ('1','5','9','d') THEN '9' "
        f"WHEN {nibble} IN ('2','6','a','e') THEN 'a' ELSE 'b' END"
    )
    raw = (
        f"substr({digest},1,12) || '5' || substr({digest},14,3) || "
        f"{variant} || substr({digest},18,15)"
    )
    return (
        f"cast(substr({raw},1,8)||'-'||substr({raw},9,4)||'-'||"
        f"substr({raw},13,4)||'-'||substr({raw},17,4)||'-'||"
        f"substr({raw},21,12) AS UUID)"
    )


def concat_name(*parts: str) -> str:
    expressions = [
        part if part.startswith(("cast(", "entity.", "'")) else sql_literal(part) for part in parts
    ]
    return " || ':' || ".join(expressions)


def sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


__all__ = [
    "concat_name",
    "join_columns",
    "relationship_interval",
    "sql_literal",
    "time_series_interval",
    "uuid5_sql",
    "valid_identity",
]
