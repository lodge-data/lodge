"""Filter-spec → SQL compiler.

Compiles a structured ``FilterSpec`` (JSON-shaped, operator-
authored via the form builder) into a Postgres ``SELECT``
statement that becomes the ``source_code`` of a kind=``sql``
transform. Lets non-coders stand up filtered / aggregated
datatables without writing SQL.

Threat model:

The spec arrives as user-supplied JSON. A naive
``f"WHERE {column} = {value}"`` interpolation reproduces every
SQL-injection vector the SQL executor was built to defend
against — and the resulting source_code would land in the DB
already-poisoned, with the executor's runtime guards firing
too late to help. The compiler is the choke point; bugs here
are catastrophic.

Layered defense:

1. **Identifiers** (column names, table names, aliases) go
   through the executor's :data:`PG_IDENT_RE` allowlist + double-
   quoted via :func:`quote_ident` before string substitution.
2. **Operators** + **aggregation functions** are matched
   against frozenset allowlists. Anything else raises
   :class:`InvalidFilterSpecError` before the SQL is built.
3. **Values** are typed (``str``, ``int``, ``float``, ``bool``,
   ``None``) and rendered via :func:`_quote_literal` which
   never accepts a free-form string into raw SQL — strings go
   through Postgres's E'...' escape syntax with deterministic
   character escaping.
4. **Source datatable** is resolved by id and verified to
   belong to the caller's project BEFORE the SQL is built —
   no chance to point at another project's pg_table_name.
5. **Result schema** verified against the source datatable's
   declared columns at compile time so a typo on
   ``filters[].column`` raises 422 at create time, not 400 at
   /run time.

The compiled SQL is still parsed by the SQL executor on
/run so this module is layer-2 of a defense-in-depth pair —
even if a bug here lets through something dangerous, the
executor's sqlparse + token walk catches DDL / DML / forbidden
keywords. But the goal here is to never produce SQL the
executor would have to reject.

Out of scope (separate features, not gaps here):

- JOIN across multiple datatables. The spec is single-source
  for v1; cross-table joins are a separate feature with their own
  permission considerations.
- Subqueries / CTEs. Operators who need them author SQL
  transforms directly — the form-builder is for the
  filter+aggregate base case.
- ORDER BY. Could be added trivially but isn't on the v1
  Contour-comparable feature list.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Optional

from sqlmodel import Session

from backend.core.security.sql_safety import (
    PG_IDENT_RE,
    is_valid_data_table_name,
    quote_ident,
)
from backend.models.tables.data_tables import DataTable

# Operators allowed in WHERE clauses. Each maps to its Postgres
# representation. ``IS NULL`` / ``IS NOT NULL`` take no value;
# everything else takes one. ``IN`` takes a list.
_OPERATOR_MAP: dict[str, str] = {
    "eq": "=",
    "ne": "!=",
    "lt": "<",
    "le": "<=",
    "gt": ">",
    "ge": ">=",
    "is_null": "IS NULL",
    "is_not_null": "IS NOT NULL",
    "like": "LIKE",
    "ilike": "ILIKE",
    "in": "IN",
}

_OPERATORS_NO_VALUE = frozenset({"is_null", "is_not_null"})
_OPERATORS_LIST_VALUE = frozenset({"in"})


# Aggregation functions allowed in SELECT. Each maps to a
# Postgres function. ``count_distinct`` is rendered as
# ``COUNT(DISTINCT col)`` — the only non-trivial mapping.
_AGGREGATION_MAP: dict[str, str] = {
    "count": "COUNT",
    "count_distinct": "COUNT(DISTINCT)",  # special-cased in render
    "sum": "SUM",
    "avg": "AVG",
    "min": "MIN",
    "max": "MAX",
}


# Cap on sizes — defense-in-depth against a malicious / typoed
# spec building a SELECT with thousands of OR'd conditions.
MAX_FILTERS = 64
MAX_GROUP_BY = 16
MAX_AGGREGATIONS = 16
MAX_LIKE_PATTERN_LEN = 256
MAX_IN_VALUES = 256
DEFAULT_LIMIT = 1_000
MAX_LIMIT = 100_000


class InvalidFilterSpecError(Exception):
    """Raised when the spec violates the compiler's contract.
    Caller maps this to a 422 with a clean message. Never
    contains raw user input concatenated into SQL — the message
    points at the field that failed."""


@dataclass(frozen=True)
class FilterClause:
    column: str
    operator: str
    value: Any  # narrowed at validation time


@dataclass(frozen=True)
class Aggregation:
    function: str
    column: Optional[str]  # None only valid for count(*) — operator passes "*"
    alias: str


@dataclass(frozen=True)
class CompiledTransform:
    """Result of :func:`compile_filter_spec`.

    The compiled SQL plus the inputs descriptor we want stamped
    on ``Transform.inputs`` so the lineage walker emits
    the same upstream→transform edge a hand-authored transform
    would.
    """

    sql: str
    source_datatable_id: uuid.UUID
    inputs: list[dict[str, str]]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _check_identifier(value: str, field: str) -> str:
    if not isinstance(value, str) or not PG_IDENT_RE.fullmatch(value):
        raise InvalidFilterSpecError(f"{field}={value!r} must match {PG_IDENT_RE.pattern}")
    return value


def _quote_literal(value: Any, *, field: str) -> str:
    """Render a Python value as a SQL literal that can be safely
    inlined. NEVER accepts a free-form string concatenation —
    strings go through Postgres's E'...' escape syntax with
    deterministic character escaping.

    Supported types: ``None``, ``bool``, ``int``, ``float``,
    ``str``. Anything else raises.
    """
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        # ``bool`` is a subclass of ``int`` — check it FIRST.
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # Reject NaN/Inf — they don't round-trip safely through
        # Postgres's literal-rendering.
        if value != value or value in (float("inf"), float("-inf")):
            raise InvalidFilterSpecError(f"{field} float value must be finite (no NaN/Inf)")
        return repr(value)
    if isinstance(value, str):
        # Reject NUL bytes BEFORE escape — Postgres's E'...'
        # syntax accepts them in the literal, but psycopg2
        # rejects them at execution time with a confusing
        # message, AND a NUL inside the closing quote can
        # confuse the executor's sqlparse-based validator. Better
        # to fail at compile time with a clean error.
        if "\x00" in value:
            raise InvalidFilterSpecError(f"{field} string value must not contain NUL bytes")
        # Postgres E'...' string with explicit backslash escape.
        # We escape:
        #   - backslash (\\)
        #   - single quote (\')
        # Other characters pass through unchanged. The E-prefix
        # tells Postgres to honor the backslash escape (without
        # E, two backslashes mean literal two backslashes per
        # standard_conforming_strings).
        escaped = value.replace("\\", "\\\\").replace("'", "\\'")
        return f"E'{escaped}'"
    raise InvalidFilterSpecError(f"{field} value type {type(value).__name__} not supported")


def _validate_filter_clause(raw: Any, idx: int) -> FilterClause:
    if not isinstance(raw, dict):
        raise InvalidFilterSpecError(f"filters[{idx}] must be an object")
    column = _check_identifier(raw.get("column"), f"filters[{idx}].column")
    operator = raw.get("operator")
    if operator not in _OPERATOR_MAP:
        valid = ", ".join(sorted(_OPERATOR_MAP))
        raise InvalidFilterSpecError(
            f"filters[{idx}].operator={operator!r} must be one of: {valid}"
        )
    value = raw.get("value")
    if operator in _OPERATORS_NO_VALUE:
        if value is not None:
            raise InvalidFilterSpecError(f"filters[{idx}] operator={operator!r} accepts no value")
    elif operator in _OPERATORS_LIST_VALUE:
        if not isinstance(value, list):
            raise InvalidFilterSpecError(f"filters[{idx}] operator='in' requires a list of values")
        if not value:
            raise InvalidFilterSpecError(f"filters[{idx}] operator='in' list must not be empty")
        if len(value) > MAX_IN_VALUES:
            raise InvalidFilterSpecError(
                f"filters[{idx}] operator='in' list exceeds {MAX_IN_VALUES} values"
            )
    else:
        if value is None:
            raise InvalidFilterSpecError(
                f"filters[{idx}].value is required for operator={operator!r}"
            )
    if operator in ("like", "ilike"):
        if not isinstance(value, str):
            raise InvalidFilterSpecError(
                f"filters[{idx}].value must be a string for operator={operator!r}"
            )
        if len(value) > MAX_LIKE_PATTERN_LEN:
            raise InvalidFilterSpecError(
                f"filters[{idx}].value exceeds {MAX_LIKE_PATTERN_LEN} chars"
            )
    return FilterClause(column=column, operator=operator, value=value)


def _validate_aggregation(raw: Any, idx: int) -> Aggregation:
    if not isinstance(raw, dict):
        raise InvalidFilterSpecError(f"aggregations[{idx}] must be an object")
    function = raw.get("function")
    if function not in _AGGREGATION_MAP:
        valid = ", ".join(sorted(_AGGREGATION_MAP))
        raise InvalidFilterSpecError(
            f"aggregations[{idx}].function={function!r} must be one of: {valid}"
        )
    column = raw.get("column")
    if column is not None and column != "*":
        _check_identifier(column, f"aggregations[{idx}].column")
    if function != "count" and column in (None, "*"):
        raise InvalidFilterSpecError(
            f"aggregations[{idx}].column is required for function={function!r}; "
            "only count() may use '*'"
        )
    alias = raw.get("alias")
    if not isinstance(alias, str) or not PG_IDENT_RE.fullmatch(alias):
        raise InvalidFilterSpecError(f"aggregations[{idx}].alias must match {PG_IDENT_RE.pattern}")
    return Aggregation(function=function, column=column, alias=alias)


# ---------------------------------------------------------------------------
# Compile
# ---------------------------------------------------------------------------


def compile_filter_spec(
    session: Session,
    *,
    project_id: uuid.UUID,
    spec: dict[str, Any],
) -> CompiledTransform:
    """Convert a filter spec into a SQL ``SELECT`` ready to
    become a kind=sql ``Transform.source_code``.

    Validates against the source DataTable's declared columns
    at compile time. The compiled SQL is then re-validated by
    the SQL executor on /run — defense-in-depth.

    Raises :class:`InvalidFilterSpecError` (mapped to HTTP 422
    by the API) on any shape violation.
    """
    if not isinstance(spec, dict):
        raise InvalidFilterSpecError("spec must be a JSON object")

    raw_source_id = spec.get("source_datatable_id")
    if not raw_source_id:
        raise InvalidFilterSpecError("spec.source_datatable_id is required")
    try:
        source_id = uuid.UUID(str(raw_source_id))
    except (ValueError, TypeError) as exc:
        raise InvalidFilterSpecError("spec.source_datatable_id must be a UUID") from exc

    source = session.get(DataTable, source_id)
    if source is None or source.project_id != project_id:
        # Cross-project read defense — same posture the input
        # resolver uses for cross-project rejection.
        raise InvalidFilterSpecError(
            "source_datatable_id does not reference a datatable in this project"
        )
    if not is_valid_data_table_name(source.pg_table_name):
        # Defense-in-depth: build_data_table_name should always
        # produce a regex-valid name. If a future writer
        # bypasses that helper and lands an unsafe pg_table_name
        # the executor would also reject it — but better to
        # fail at compile time with a clear error.
        raise InvalidFilterSpecError("source datatable's backing table name failed validation")

    declared_cols: set[str] = {
        c.get("name", "")
        for c in (source.columns or [])
        if isinstance(c, dict) and isinstance(c.get("name"), str)
    }
    if not declared_cols:
        raise InvalidFilterSpecError(
            "source datatable has no declared columns; cannot compile filter spec"
        )

    def _ensure_column_in_source(col: str, field: str) -> None:
        if col not in declared_cols:
            raise InvalidFilterSpecError(f"{field}={col!r} is not a column of the source datatable")

    raw_filters = spec.get("filters") or []
    if not isinstance(raw_filters, list):
        raise InvalidFilterSpecError("spec.filters must be a list")
    if len(raw_filters) > MAX_FILTERS:
        raise InvalidFilterSpecError(f"spec.filters exceeds {MAX_FILTERS} entries")
    filters = [_validate_filter_clause(f, i) for i, f in enumerate(raw_filters)]
    for i, f in enumerate(filters):
        _ensure_column_in_source(f.column, f"filters[{i}].column")

    raw_group_by = spec.get("group_by") or []
    if not isinstance(raw_group_by, list):
        raise InvalidFilterSpecError("spec.group_by must be a list")
    if len(raw_group_by) > MAX_GROUP_BY:
        raise InvalidFilterSpecError(f"spec.group_by exceeds {MAX_GROUP_BY} columns")
    group_by = [_check_identifier(c, f"group_by[{i}]") for i, c in enumerate(raw_group_by)]
    for i, c in enumerate(group_by):
        _ensure_column_in_source(c, f"group_by[{i}]")

    raw_aggs = spec.get("aggregations") or []
    if not isinstance(raw_aggs, list):
        raise InvalidFilterSpecError("spec.aggregations must be a list")
    if len(raw_aggs) > MAX_AGGREGATIONS:
        raise InvalidFilterSpecError(f"spec.aggregations exceeds {MAX_AGGREGATIONS} entries")
    aggs = [_validate_aggregation(a, i) for i, a in enumerate(raw_aggs)]
    for i, a in enumerate(aggs):
        if a.column is not None and a.column != "*":
            _ensure_column_in_source(a.column, f"aggregations[{i}].column")
    # Alias collision check — aggregations + group_by share the
    # SELECT-list namespace.
    used_aliases = set(group_by)
    for i, a in enumerate(aggs):
        if a.alias in used_aliases:
            raise InvalidFilterSpecError(
                f"aggregations[{i}].alias={a.alias!r} collides with another SELECT-list name"
            )
        used_aliases.add(a.alias)

    raw_limit = spec.get("limit", DEFAULT_LIMIT)
    if not isinstance(raw_limit, int) or isinstance(raw_limit, bool):
        raise InvalidFilterSpecError("spec.limit must be an integer")
    if raw_limit < 1 or raw_limit > MAX_LIMIT:
        raise InvalidFilterSpecError(f"spec.limit must be in [1, {MAX_LIMIT}]")

    # Aggregation-mode invariant: if any aggregations are
    # declared, every non-aggregated SELECT-list column must
    # be in GROUP BY. The simplest enforcement: when
    # aggregations are present, the SELECT list IS group_by +
    # aggregations and nothing else.
    if aggs:
        if not group_by:
            # COUNT(*) of the whole table is a valid use case
            # (one row out, no grouping). Allow it.
            pass
        select_clauses: list[str] = []
        for col in group_by:
            select_clauses.append(quote_ident(col))
        for a in aggs:
            select_clauses.append(_render_aggregation(a))
    else:
        # No aggregations -> projection. group_by alone (without
        # aggs) is a degenerate case; reject so the operator
        # uses an aggregation explicitly.
        if group_by:
            raise InvalidFilterSpecError("spec.group_by requires at least one aggregation")
        # SELECT * for a row-filter projection. We could enumerate
        # the source's columns here, but * is simpler and the
        # downstream pg_dump / lineage tooling handles it fine.
        select_clauses = ["*"]

    sql_parts: list[str] = []
    sql_parts.append(f"SELECT {', '.join(select_clauses)}")
    sql_parts.append(f"FROM {quote_ident(source.pg_table_name)}")
    if filters:
        where = " AND ".join(_render_filter(f) for f in filters)
        sql_parts.append(f"WHERE {where}")
    if aggs and group_by:
        sql_parts.append(f"GROUP BY {', '.join(quote_ident(c) for c in group_by)}")
    sql_parts.append(f"LIMIT {raw_limit}")

    sql = "\n".join(sql_parts)

    # Wire the source as a transform input so the lineage
    # walker emits the upstream-datatable→transform edge.
    inputs = [
        {
            "name": "source",
            "kind": "datatable",
            "id": str(source.id),
        }
    ]

    return CompiledTransform(
        sql=sql,
        source_datatable_id=source.id,
        inputs=inputs,
    )


def _render_aggregation(a: Aggregation) -> str:
    """Render one aggregation as a SELECT-list expression
    ``FUNC(<column>) AS "<alias>"``. ``count_distinct`` becomes
    ``COUNT(DISTINCT col)``."""
    if a.function == "count_distinct":
        # column is required + identifier-validated upstream.
        col_expr = quote_ident(a.column) if a.column else "*"
        return f"COUNT(DISTINCT {col_expr}) AS {quote_ident(a.alias)}"
    func = _AGGREGATION_MAP[a.function]
    if a.function == "count" and (a.column is None or a.column == "*"):
        col_expr = "*"
    else:
        # column is required + identifier-validated upstream.
        col_expr = quote_ident(a.column) if a.column else "*"
    return f"{func}({col_expr}) AS {quote_ident(a.alias)}"


def _render_filter(f: FilterClause) -> str:
    """Render one WHERE clause."""
    op_sql = _OPERATOR_MAP[f.operator]
    col = quote_ident(f.column)
    if f.operator in _OPERATORS_NO_VALUE:
        return f"{col} {op_sql}"
    if f.operator in _OPERATORS_LIST_VALUE:
        rendered = ", ".join(
            _quote_literal(v, field=f"filters.{f.column}.in[{i}]") for i, v in enumerate(f.value)
        )
        return f"{col} IN ({rendered})"
    literal = _quote_literal(f.value, field=f"filters.{f.column}.value")
    return f"{col} {op_sql} {literal}"


__all__ = [
    "DEFAULT_LIMIT",
    "MAX_AGGREGATIONS",
    "MAX_FILTERS",
    "MAX_GROUP_BY",
    "MAX_IN_VALUES",
    "MAX_LIKE_PATTERN_LEN",
    "MAX_LIMIT",
    "Aggregation",
    "CompiledTransform",
    "FilterClause",
    "InvalidFilterSpecError",
    "compile_filter_spec",
]
