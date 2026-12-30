"""Which input rows each output row of a SQL transform was built from.

A SQL transform's SELECT is rewritten so that every row also carries the rows
it came from. The rewrite runs on DuckDB's own parse tree (``json_serialize_sql``)
and follows the query's shape:

* every reference to an input table reads it with one more column, holding
  that row's own reference;
* a join concatenates the references of both sides (a semi or anti join only
  keeps the left side's, since the right side contributes no values);
* an aggregate, ``DISTINCT`` or ``UNION`` collects the references of every row
  it folds into one;
* ``UNION ALL`` and ``DISTINCT ON`` keep each row's own references;
* CTEs and subqueries in ``FROM`` pass their references on.

Filters, ``IN``/``EXISTS`` subqueries and window functions decide which rows
appear or compute over neighbours, but do not place another row's values in
the output row, so they add no references.

The rewritten query is run against the same input snapshots and its rows,
without the extra column, must equal the original result as a multiset.
Anything else (a construct the rewrite does not cover, an error, a mismatch)
records why the rows could not be traced instead of recording a trail that
might be wrong. The materialized data always comes from the original query.
"""

from __future__ import annotations

import hashlib
import json
import math
from array import array
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

SOURCE_COLUMN = "__lodge_src"
# Past this many output rows the second run and the row matching cost more
# than a trail is worth; the table says its rows were not traced.
MAX_TRACED_ROWS = 2_000_000
# Rows compared at a time. As Python rows, a million rows of a dozen columns
# take over two gigabytes, which killed the process running the transform.
MATCH_BATCH_ROWS = 20_000


class RowSourcesUnsupported(Exception):
    """The query cannot be traced row by row; ``reason`` says why, for readers."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class TracedInput:
    """One input a query may read: its position in the trace and whether it has row ids."""

    index: int
    has_row_ids: bool
    # The input's columns in order, so a whole-row value (``to_json(t)``) is
    # rebuilt without the reference column.
    columns: tuple[str, ...] = ()
    # ``__row_id`` is read only for the trace: the query never sees it.
    row_id_added: bool = False


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class _Parser:
    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self.aggregates = {
            str(row[0]).lower()
            for row in conn.execute(
                "SELECT DISTINCT function_name FROM duckdb_functions() "
                "WHERE function_type = 'aggregate'"
            ).fetchall()
        }

    def statement(self, sql: str) -> dict[str, Any]:
        tree = json.loads(self.conn.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
        if tree.get("error"):
            raise RowSourcesUnsupported("parse")
        statements = tree.get("statements") or []
        if len(statements) != 1:
            raise RowSourcesUnsupported("statements")
        return tree

    def node(self, sql: str) -> dict[str, Any]:
        return self.statement(sql)["statements"][0]["node"]

    def expression(self, sql: str) -> dict[str, Any]:
        return self.node(f"SELECT {sql}")["select_list"][0]

    def table_ref(self, sql: str) -> dict[str, Any]:
        return self.node(f"SELECT * FROM {sql}")["from_table"]

    def to_sql(self, tree: dict[str, Any]) -> str:
        return self.conn.execute("SELECT json_deserialize_sql(?)", [json.dumps(tree)]).fetchone()[0]


class _Rewriter:
    """Rewrites one statement's query nodes in place."""

    def __init__(self, parser: _Parser, inputs: Mapping[str, TracedInput]) -> None:
        self.parser = parser
        self.inputs = {name.lower(): traced for name, traced in inputs.items()}
        self._aliases = 0
        self._row_columns: dict[str, tuple[str, ...]] = {}

    # Query nodes --------------------------------------------------------

    def query(self, node: dict[str, Any], *, emit: bool, ctes: frozenset[str]) -> dict[str, Any]:
        # A nested query has its own FROM; the enclosing one's bindings come back after it.
        enclosing = self._row_columns
        try:
            return self._query(node, emit=emit, ctes=ctes)
        finally:
            self._row_columns = enclosing

    def _query(self, node: dict[str, Any], *, emit: bool, ctes: frozenset[str]) -> dict[str, Any]:
        ctes = self._ctes(node, ctes)
        kind = node.get("type")
        if kind == "SELECT_NODE":
            return self._select(node, emit=emit, ctes=ctes)
        if kind == "SET_OPERATION_NODE":
            return self._set_operation(node, emit=emit, ctes=ctes)
        raise RowSourcesUnsupported("query_node")

    def _ctes(self, node: dict[str, Any], visible: frozenset[str]) -> frozenset[str]:
        entries = (node.get("cte_map") or {}).get("map") or []
        names = set(visible)
        for entry in entries:
            name = str(entry.get("key") or "").lower()
            value = entry.get("value") or {}
            if value.get("aliases"):
                raise RowSourcesUnsupported("cte_column_aliases")
            query = (value.get("query") or {}).get("node")
            if not name or query is None:
                raise RowSourcesUnsupported("cte")
            # A CTE sees the CTEs before it; one that names itself is recursive.
            if _names_table(query, name):
                raise RowSourcesUnsupported("recursive_cte")
            value["query"]["node"] = self.query(query, emit=True, ctes=frozenset(names))
            names.add(name)
        return frozenset(names)

    def _set_operation(
        self, node: dict[str, Any], *, emit: bool, ctes: frozenset[str]
    ) -> dict[str, Any]:
        children = node.get("children")
        if emit and node.get("setop_type") not in {"UNION", "UNION_BY_NAME"}:
            raise RowSourcesUnsupported("set_operation")
        if children is None:
            for key in ("left", "right"):
                node[key] = self.query(node[key], emit=emit, ctes=ctes)
        else:
            node["children"] = [self.query(child, emit=emit, ctes=ctes) for child in children]
        if emit and not node.get("setop_all", False):
            # UNION removes duplicates: one output row stands for every equal row.
            node["setop_all"] = True
            return self._collapse_duplicates(node)
        return node

    def _select(self, node: dict[str, Any], *, emit: bool, ctes: frozenset[str]) -> dict[str, Any]:
        sources, provides, row_columns = self._from(node, ctes)
        self._exclude_from_stars(node, provides)
        for key in ("where_clause", "having", "qualify", "select_list", "group_expressions"):
            self._nested_subqueries(node.get(key), ctes)
            node[key] = self._row_values(node.get(key), provides, row_columns)
        if not emit:
            return node
        distinct = [m for m in node.get("modifiers") or [] if m.get("type") == "DISTINCT_MODIFIER"]
        plain_distinct = bool(distinct) and not distinct[0].get("distinct_on_targets")
        row_refs = self._concat(sources)
        aggregated = self._is_aggregate(node)
        value = f"flatten(list({row_refs}))" if aggregated else row_refs
        column = self.parser.expression(f"{value} AS {_quote(SOURCE_COLUMN)}")
        node["select_list"].append(column)
        if plain_distinct and not aggregated:
            node["modifiers"] = [m for m in node["modifiers"] if m is not distinct[0]]
            return self._collapse_duplicates(node)
        return node

    def _collapse_duplicates(self, node: dict[str, Any]) -> dict[str, Any]:
        """One row per distinct value, carrying every equal row's references."""
        src = _quote(SOURCE_COLUMN)
        outer = self.parser.node(
            f"SELECT * EXCLUDE ({src}), flatten(list({src})) AS {src} "
            f'FROM (SELECT 1) AS "__lodge_distinct" GROUP BY ALL'
        )
        modifiers = node.get("modifiers") or []
        # ORDER BY and LIMIT apply to the de-duplicated rows.
        node["modifiers"] = []
        outer["modifiers"] = modifiers
        outer["from_table"]["subquery"]["node"] = node
        return outer

    def _is_aggregate(self, node: dict[str, Any]) -> bool:
        if node.get("group_expressions") or node.get("aggregate_handling") == "FORCE_AGGREGATES":
            return True
        if node.get("having") is not None:
            return True
        return any(self._has_aggregate(expr) for expr in node.get("select_list") or [])

    def _has_aggregate(self, expr: Any) -> bool:
        if isinstance(expr, list):
            return any(self._has_aggregate(item) for item in expr)
        if not isinstance(expr, dict):
            return False
        cls = expr.get("class")
        if cls in {"SUBQUERY", "WINDOW"}:
            return False
        if (
            cls == "FUNCTION"
            and str(expr.get("function_name", "")).lower() in self.parser.aggregates
        ):
            return True
        return any(self._has_aggregate(value) for value in expr.values())

    # FROM ----------------------------------------------------------------

    def _from(
        self, node: dict[str, Any], ctes: frozenset[str]
    ) -> tuple[list[str], set[str], dict[str, tuple[str, ...]]]:
        """Rewrite ``FROM``; return the reference expressions, the bindings that
        carry one, and each input binding's own columns."""
        provides: set[str] = set()
        sources: list[str] = []
        self._row_columns = {}
        ref = node.get("from_table")
        if ref is not None:
            node["from_table"] = self._table_ref(ref, ctes, sources, provides)
        return sources, provides, self._row_columns

    def _row_values(
        self, expr: Any, provides: set[str], row_columns: dict[str, tuple[str, ...]]
    ) -> Any:
        """A whole row used as a value (``to_json(t)``) is rebuilt from its own columns."""
        if isinstance(expr, list):
            return [self._row_values(item, provides, row_columns) for item in expr]
        if not isinstance(expr, dict) or expr.get("class") == "SUBQUERY":
            return expr
        names = expr.get("column_names")
        if expr.get("class") == "COLUMN_REF" and isinstance(names, list) and len(names) == 1:
            binding = str(names[0]).lower()
            columns = row_columns.get(binding)
            is_column = any(
                binding in {name.lower() for name in cols} for cols in row_columns.values()
            )
            if binding in provides and not is_column:
                if not columns:
                    raise RowSourcesUnsupported("row_value")
                fields = ", ".join(
                    f"{_quote(name)} := {_quote(names[0])}.{_quote(name)}" for name in columns
                )
                rebuilt = self.parser.expression(f"struct_pack({fields})")
                rebuilt["alias"] = expr.get("alias", "")
                return rebuilt
            return expr
        return {key: self._row_values(value, provides, row_columns) for key, value in expr.items()}

    def _table_ref(
        self,
        ref: dict[str, Any],
        ctes: frozenset[str],
        sources: list[str],
        provides: set[str],
    ) -> dict[str, Any]:
        kind = ref.get("type")
        if kind == "EMPTY":
            return ref
        if kind == "TABLE_FUNCTION":
            # range(), unnest() and the like produce values, not input rows.
            return ref
        if kind == "BASE_TABLE":
            return self._base_table(ref, ctes, sources, provides)
        if kind == "SUBQUERY":
            subquery = ref["subquery"]["node"]
            ref["subquery"]["node"] = self.query(subquery, emit=True, ctes=ctes)
            binding = ref.get("alias") or self._fresh_alias()
            ref["alias"] = binding
            self._bind(binding, sources, provides)
            return ref
        if kind == "JOIN":
            if ref.get("ref_type") == "NATURAL":
                raise RowSourcesUnsupported("natural_join")
            ref["left"] = self._table_ref(ref["left"], ctes, sources, provides)
            if ref.get("join_type") in {"SEMI", "ANTI"}:
                # The right side decides which left rows appear; it adds no values.
                ignored: list[str] = []
                ref["right"] = self._table_ref(ref["right"], ctes, ignored, provides)
            else:
                ref["right"] = self._table_ref(ref["right"], ctes, sources, provides)
            self._nested_subqueries(ref.get("condition"), ctes)
            return ref
        raise RowSourcesUnsupported(f"table_ref_{str(kind).lower()}")

    def _base_table(
        self,
        ref: dict[str, Any],
        ctes: frozenset[str],
        sources: list[str],
        provides: set[str],
    ) -> dict[str, Any]:
        if ref.get("schema_name") or ref.get("catalog_name") or ref.get("at_clause"):
            raise RowSourcesUnsupported("qualified_table")
        name = str(ref.get("table_name") or "")
        binding = ref.get("alias") or name
        if name.lower() in ctes:
            self._bind(binding, sources, provides)
            return ref
        traced = self.inputs.get(name.lower())
        if traced is None:
            raise RowSourcesUnsupported("unknown_table")
        refs = (
            f"['{traced.index}:' || COALESCE(CAST(\"__row_id\" AS VARCHAR), '')]"
            if traced.has_row_ids
            else "[]::VARCHAR[]"
        )
        source = _quote(SOURCE_COLUMN)
        star = '* EXCLUDE ("__row_id")' if traced.row_id_added else "*"
        wrapped = self.parser.table_ref(
            f"(SELECT {star}, {refs} AS {source} FROM {_quote(name)}) AS {_quote(binding)}"
        )
        if ref.get("column_name_alias"):
            wrapped["column_name_alias"] = ref["column_name_alias"]
        if ref.get("sample") is not None:
            raise RowSourcesUnsupported("sample")
        self._bind(binding, sources, provides)
        self._row_columns[binding.lower()] = tuple(ref.get("column_name_alias") or ()) + tuple(
            traced.columns[len(ref.get("column_name_alias") or ()) :]
        )
        return wrapped

    def _bind(self, binding: str, sources: list[str], provides: set[str]) -> None:
        provides.add(binding.lower())
        sources.append(f"{_quote(binding)}.{_quote(SOURCE_COLUMN)}")

    def _fresh_alias(self) -> str:
        self._aliases += 1
        return f"__lodge_subquery_{self._aliases}"

    def _concat(self, sources: list[str]) -> str:
        if not sources:
            return "[]::VARCHAR[]"
        parts = [f"coalesce({source}, []::VARCHAR[])" for source in sources]
        expr = parts[0]
        for part in parts[1:]:
            expr = f"list_concat({expr}, {part})"
        return expr

    # Stars and nested subqueries -----------------------------------------

    def _exclude_from_stars(self, node: dict[str, Any], provides: set[str]) -> None:
        for expr in node.get("select_list") or []:
            if expr.get("class") != "STAR":
                continue
            if expr.get("columns"):
                raise RowSourcesUnsupported("columns_expression")
            relation = str(expr.get("relation_name") or "").lower()
            carries = relation in provides if relation else bool(provides)
            if carries:
                expr.setdefault("exclude_list", []).append(SOURCE_COLUMN)

    def _nested_subqueries(self, expr: Any, ctes: frozenset[str]) -> None:
        """Subqueries in expressions read inputs too; they emit nothing extra."""
        if isinstance(expr, list):
            for item in expr:
                self._nested_subqueries(item, ctes)
            return
        if not isinstance(expr, dict):
            return
        if expr.get("class") == "SUBQUERY" and isinstance(expr.get("subquery"), dict):
            inner = expr["subquery"]["node"]
            expr["subquery"]["node"] = self.query(inner, emit=False, ctes=ctes)
            self._nested_subqueries(expr.get("child"), ctes)
            return
        for value in expr.values():
            self._nested_subqueries(value, ctes)


def _names_table(node: Any, name: str) -> bool:
    if isinstance(node, list):
        return any(_names_table(item, name) for item in node)
    if not isinstance(node, dict):
        return False
    if node.get("type") == "BASE_TABLE" and str(node.get("table_name", "")).lower() == name:
        return True
    return any(_names_table(value, name) for value in node.values())


def rewrite_with_row_sources(conn: Any, select_sql: str, inputs: Mapping[str, TracedInput]) -> str:
    """``select_sql`` with one more output column, ``__lodge_src``, of ``"<input>:<row id>"``.

    ``inputs`` maps every table name the query may read to its trace index.
    Raises :class:`RowSourcesUnsupported` when the query cannot be traced.
    """
    parser = _Parser(conn)
    tree = parser.statement(select_sql)
    statement = tree["statements"][0]
    statement["node"] = _Rewriter(parser, inputs).query(
        statement["node"], emit=True, ctes=frozenset()
    )
    return parser.to_sql(tree)


def _canonical(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        return value
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _canonical(item) for key, item in value.items()}
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (str, int, bool)):
        return value
    return str(value)


def _row_keys(table: Any, columns: list[str]) -> Iterator[bytes]:
    """A fixed-size key per row, so a large result is never held as Python rows."""
    for start in range(0, table.num_rows, MATCH_BATCH_ROWS):
        for row in table.slice(start, MATCH_BATCH_ROWS).select(columns).to_pylist():
            values = json.dumps([_canonical(row[name]) for name in columns], default=str)
            yield hashlib.blake2b(values.encode("utf-8", "surrogatepass"), digest_size=16).digest()


def _same_rows_in_order(original: Any, traced: Any, columns: list[str]) -> bool:
    """Whether both results hold the same rows in the same order, batch by batch."""
    for start in range(0, original.num_rows, MATCH_BATCH_ROWS):
        left = original.slice(start, MATCH_BATCH_ROWS).select(columns)
        right = traced.slice(start, MATCH_BATCH_ROWS).select(columns)
        # Arrow's comparison misses equal rows that hold NaN; their keys do not.
        if not left.equals(right) and any(
            a != b for a, b in zip(_row_keys(left, columns), _row_keys(right, columns), strict=True)
        ):
            return False
    return True


def match_row_sources(original: Any, traced: Any) -> Any:
    """The traced run's reference column, in the order of the original's rows.

    Equal rows are paired in order. Raises :class:`RowSourcesUnsupported` when
    the two results are not the same rows. Both runs usually return their rows
    in the same order; only when they do not are the rows matched by key.
    """
    columns = [str(name) for name in original.column_names]
    traced_columns = [str(name) for name in traced.column_names]
    if traced_columns != [*columns, SOURCE_COLUMN] or original.num_rows != traced.num_rows:
        raise RowSourcesUnsupported("result_mismatch")
    refs = traced.column(SOURCE_COLUMN)
    if _same_rows_in_order(original, traced, columns):
        return refs

    import pyarrow as pa

    # The next unused traced row per key, each pointing at the one after it.
    first: dict[bytes, int] = {}
    last: dict[bytes, int] = {}
    following = array("q", [-1]) * traced.num_rows
    for index, key in enumerate(_row_keys(traced, columns)):
        if key in last:
            following[last[key]] = index
        else:
            first[key] = index
        last[key] = index
    del last
    order = array("q")
    for key in _row_keys(original, columns):
        index = first.get(key, -1)
        if index < 0:
            raise RowSourcesUnsupported("result_mismatch")
        order.append(index)
        first[key] = following[index]
    return refs.take(pa.array(order, type=pa.int64()))


__all__ = [
    "MAX_TRACED_ROWS",
    "RowSourcesUnsupported",
    "SOURCE_COLUMN",
    "TracedInput",
    "match_row_sources",
    "rewrite_with_row_sources",
]
