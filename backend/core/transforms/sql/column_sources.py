"""Column dependencies of a SQL projection, bound to its declared input tables.

These are expression dependencies, not claims about which COALESCE/CASE branch
supplied a particular value. Row provenance narrows them to that row's inputs.
Unknown or ambiguous bindings yield no claim instead of a guessed source.
An expression that cannot be bound withholds the claim for the columns computed
from it only; a query whose structure cannot be bound makes no claim at all.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any

import duckdb

logger = logging.getLogger(__name__)
Ref = tuple[str, str]
#: ``None`` marks a column whose dependencies cannot be claimed.
Columns = list[tuple[str, set[Ref] | None]]


class UnsupportedColumns(ValueError):
    """The query's structure cannot be bound, so no column can be claimed."""


class ColumnResolver:
    def __init__(self, inputs: Mapping[str, Columns]):
        self.inputs = {key.casefold(): value for key, value in inputs.items()}

    def query(self, node: dict, ctes: Mapping[str, Columns]) -> Columns:
        ctes = dict(ctes)
        for entry in (node.get("cte_map") or {}).get("map", []):
            value = entry["value"]
            columns = self.query(value["query"]["node"], ctes)
            ctes[entry["key"].casefold()] = self.aliases(columns, value.get("aliases"))
        kind = node["type"]
        if kind == "SET_OPERATION_NODE":
            children = node.get("children") or [node["left"], node["right"]]
            parts = [self.query(child, ctes) for child in children]
            if node.get("setop_type") != "UNION" or len({len(p) for p in parts}) != 1:
                raise UnsupportedColumns("set operation")
            return [
                (name, _union(part[i][1] for part in parts)) for i, (name, _) in enumerate(parts[0])
            ]
        if kind != "SELECT_NODE":
            raise UnsupportedColumns("query")
        bindings = self.tables(node.get("from_table") or {"type": "EMPTY"}, ctes)
        output: Columns = []
        for expression in node["select_list"]:
            if expression.get("class") == "STAR":
                output.extend(self.star(expression, bindings))
                continue
            names = expression.get("column_names") or []
            name = expression.get("alias") or (names[-1] if names else f"@{len(output)}")
            # DuckDB permits a later projection to reference an earlier alias.
            output.append((name, self.expression(expression, bindings, output)))
        return output

    @staticmethod
    def aliases(columns: Columns, aliases: Sequence[str] | None) -> Columns:
        """Rename columns by position. Like DuckDB, a shorter list renames a prefix."""
        if not aliases:
            return columns
        if len(aliases) > len(columns):
            raise UnsupportedColumns("column aliases")
        renamed = [(name, refs) for name, (_, refs) in zip(aliases, columns, strict=False)]
        return renamed + list(columns[len(aliases) :])

    def tables(self, ref: dict, ctes: Mapping[str, Columns]) -> dict[str, Columns]:
        kind = ref["type"]
        if kind == "EMPTY":
            return {}
        if kind == "BASE_TABLE":
            name = ref["table_name"].casefold()
            columns = ctes.get(name, self.inputs.get(name))
            if columns is None:
                raise UnsupportedColumns("input")
            return {
                (ref.get("alias") or name).casefold(): self.aliases(
                    columns, ref.get("column_name_alias")
                )
            }
        if kind == "SUBQUERY":
            columns = self.query(ref["subquery"]["node"], ctes)
            return {
                (ref.get("alias") or "").casefold(): self.aliases(
                    columns, ref.get("column_name_alias")
                )
            }
        if kind == "JOIN":
            if ref.get("ref_type") == "NATURAL":
                raise UnsupportedColumns("natural join")
            left = self.tables(ref["left"], ctes)
            right = self.tables(ref["right"], ctes)
            if set(left) & set(right):
                raise UnsupportedColumns("duplicate binding")
            # USING changes star expansion and unqualified-name binding. Keep
            # this unsupported until those semantics can be proven explicitly.
            if ref.get("using_columns"):
                raise UnsupportedColumns("using join")
            return left if ref.get("join_type") in {"SEMI", "ANTI"} else left | right
        raise UnsupportedColumns("table expression")

    def star(self, expression: dict, bindings: Mapping[str, Columns]) -> Columns:
        if any(
            expression.get(key)
            for key in ("replace_list", "rename_list", "columns", "expr", "qualified_exclude_list")
        ):
            raise UnsupportedColumns("star expression")
        relation = (expression.get("relation_name") or "").casefold()
        if relation and relation not in bindings:
            raise UnsupportedColumns("star binding")
        columns = (
            bindings[relation]
            if relation
            else [item for cols in bindings.values() for item in cols]
        )
        excluded = {str(name).casefold() for name in expression.get("exclude_list", [])}
        return [(name, refs) for name, refs in columns if name.casefold() not in excluded]

    def expression(
        self, expression: Any, bindings: Mapping[str, Columns], aliases: Columns
    ) -> set[Ref] | None:
        """The expression's input columns, or ``None`` when it cannot be bound."""
        if isinstance(expression, list):
            return _union(self.expression(item, bindings, aliases) for item in expression)
        if not isinstance(expression, dict):
            return set()
        kind = expression.get("class")
        if kind == "SUBQUERY":
            # Its value can come from rows outside this row's recorded sources.
            return None
        if kind == "COLUMN_REF":
            names = [str(name).casefold() for name in expression["column_names"]]
            if len(names) > 2:
                return None
            scopes = [bindings.get(names[0], [])] if len(names) == 2 else list(bindings.values())
            found = [
                refs for scope in scopes for name, refs in scope if name.casefold() == names[-1]
            ]
            if not found and len(names) == 1 and names[0] in bindings:
                # DuckDB binds a bare relation alias as the complete row struct.
                return _union(refs for _, refs in bindings[names[0]])
            if not found and len(names) == 1:
                found = [refs for name, refs in aliases if name.casefold() == names[0]]
            # Ambiguous or unknown: no claim rather than a guessed source.
            return found[0] if len(found) == 1 else None
        if kind == "STAR":
            # COUNT(*) depends on rows, with no particular input column.
            return set()
        return _union(self.expression(value, bindings, aliases) for value in expression.values())


def _union(parts: Any) -> set[Ref] | None:
    """Every part's refs, or ``None`` when any part is unclaimed."""
    result: set[Ref] = set()
    for refs in parts:
        if refs is None:
            return None
        result |= refs
    return result


def column_dependencies(
    conn: Any, sql: str, inputs: Mapping[str, Columns], output_names: Sequence[str]
) -> dict[str, list[dict[str, str]]] | None:
    """Each claimable output column's complete dependencies, or None when the
    query's structure cannot be bound."""
    try:
        tree = json.loads(conn.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
        if tree.get("error") or len(tree.get("statements", [])) != 1:
            raise UnsupportedColumns("parse")
        columns = ColumnResolver(inputs).query(tree["statements"][0]["node"], {})
        if len(columns) != len(output_names):
            raise UnsupportedColumns("output shape")
        return {
            name: [{"table_id": table, "column": column} for table, column in sorted(refs)]
            for name, (_, refs) in zip(output_names, columns, strict=True)
            if refs is not None
        }
    except (UnsupportedColumns, KeyError, TypeError, ValueError, duckdb.Error):
        logger.info("SQL column dependencies were not recorded", exc_info=True)
        return None


def trace_sql_columns(
    session: Any, plan: Any, output_names: Sequence[str], snapshots: Mapping
) -> dict[str, list[dict[str, str]]] | None:
    from sqlmodel import col, select

    from backend.core.tables.ingestion.column_schema import sanitize_and_deduplicate_columns
    from backend.core.transforms.sql.inputs import _sql_input_alias
    from backend.models.tables.transactions import DataTableTransaction

    snapshot_ids = {value for value in snapshots.values() if value is not None}
    versions = (
        {
            version.id: version
            for version in session.exec(
                select(DataTableTransaction).where(col(DataTableTransaction.id).in_(snapshot_ids))
            ).all()
        }
        if snapshot_ids
        else {}
    )
    inputs: dict[str, Columns] = {}
    tables = [
        (_sql_input_alias(entry), entry.datatable, entry.source_entry.get("columns"))
        for entry in plan.referenced_inputs
    ]
    tables += [(table.pg_table_name, table, None) for table in plan.referenced_dts]
    for alias, table, selected in tables:
        if alias and table is not None:
            snapshot_id = snapshots.get(table.id)
            snapshot = versions.get(snapshot_id)
            if snapshot_id and (snapshot is None or snapshot.datatable_id != table.id):
                return None
            schema = snapshot.schema_snapshot if snapshot else table.columns
            wanted = {name.casefold() for name in selected} if selected else None
            inputs[alias] = [
                (column["name"], {(str(table.id), column["name"])})
                for column in schema or []
                if wanted is None or column["name"].casefold() in wanted
            ]
    with duckdb.connect() as conn:
        return column_dependencies(
            conn, plan.select_sql, inputs, sanitize_and_deduplicate_columns(list(output_names))
        )


def record_column_dependencies(
    table: Any, dependencies: dict[str, list[dict[str, str]]] | None
) -> None:
    """Attach evidence to the schema before the immutable snapshot is committed."""
    if dependencies is not None:
        for column in table.columns:
            if column["name"] in dependencies:
                column["source_columns"] = dependencies[column["name"]]
        from sqlalchemy.orm.attributes import flag_modified

        flag_modified(table, "columns")


def append_column_dependencies(
    table: Any, dependencies: dict[str, list[dict[str, str]]] | None
) -> None:
    """An append may retain only evidence valid for both old and new rows."""
    for column in table.columns or []:
        if column.get("source_columns") != (dependencies or {}).get(column["name"]):
            column.pop("source_columns", None)
    from sqlalchemy.orm.attributes import flag_modified

    flag_modified(table, "columns")
