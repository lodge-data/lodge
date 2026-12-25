"""Actual referenced-relation fields for durable agent SQL input evidence."""

from __future__ import annotations

from typing import Any

from sqlparse.sql import Identifier, TokenList
from sqlparse.tokens import Comment, Literal, Name, Wildcard

from backend.core.agent.agent_disclosure import AGENT_OPERATION
from backend.core.agent.pipeline_read_evidence import active, record_sources
from backend.core.agent.project_sql_relations import ENTITY_RELATIONS, GRAPH_RELATIONS
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.transforms.sql.parse_limits import parse

_COLUMNS: dict[str, Any] = {
    name: info for mapping in (ENTITY_RELATIONS, GRAPH_RELATIONS) for name, info in mapping.items()
}
_KIND = {
    "ontology_entities": "entity",
    "graph_nodes": "entity",
    "ontology_relationships": "relationship",
    "graph_edges": "relationship",
    "ontology_object_states": "entity",
    "ontology_operation_runs": "ontology_operation",
}


def _name(value):
    return value[1:-1].replace('""', '"') if value.startswith('"') else value.casefold()


def referenced_fields(sql: str, schemas: dict[str, list[str]]) -> dict[str, set[str] | None]:
    """Include projection, predicates, joins, grouping and ordering dependencies.

    Whole bags and wildcards retain their complete referenced relation. JSON
    paths retain their first property; dynamic paths retain the whole bag.
    """
    statements = parse(sql)
    aliases = {name.casefold(): name for name in schemas}

    def collect(group):
        for token in group.tokens:
            if isinstance(token, Identifier):
                real = token.get_real_name()
                if real and real.casefold() in aliases:
                    aliases[(token.get_alias() or real).casefold()] = aliases[real.casefold()]
            if isinstance(token, TokenList):
                collect(token)

    for statement in statements:
        collect(statement)
    fields: dict[str, set[str] | None] = {name: set() for name in schemas}
    tokens = [
        t for s in statements for t in s.flatten() if not t.is_whitespace and t.ttype not in Comment
    ]
    for index, token in enumerate(tokens):
        if (
            token.ttype not in Name
            and token.ttype is not Literal.String.Symbol
            and token.ttype is not Wildcard
        ):
            continue
        value = _name(token.value)
        qualified = index >= 2 and tokens[index - 1].value == "."
        alias = _name(tokens[index - 2].value).casefold() if qualified else None
        candidates = [aliases[alias]] if alias in aliases else list(schemas)
        if (
            value in aliases
            and not qualified
            and not (index + 1 < len(tokens) and tokens[index + 1].value == ".")
            and index > 0
            and tokens[index - 1].value.upper() in {"(", ",", "SELECT", "DISTINCT", "=", "IS", "BY"}
        ):
            # A composite row (for example to_jsonb(n)) reads its complete bag.
            fields[aliases[value]] = None
        if token.ttype is Wildcard:
            # COUNT(*) consumes the row population, without reading every cell.
            if (
                index >= 2
                and tokens[index - 1].value == "("
                and tokens[index - 2].value.casefold() == "count"
            ):
                continue
            for relation in candidates:
                fields[relation] = None
            continue
        for relation in candidates:
            matched = next(
                (name for name in schemas[relation] if name.casefold() == value.casefold()), None
            )
            selected = fields[relation]
            if matched is None or selected is None:
                continue
            if matched != "properties":
                selected.add("column:" + matched if relation in _COLUMNS else matched)
                continue
            following = tokens[index + 1 : index + 3]
            if (
                len(following) == 2
                and following[0].value in {"->", "->>"}
                and following[1].ttype in Literal.String.Single
            ):
                selected.add(following[1].value[1:-1].replace("''", "'"))
            elif (
                len(following) == 2
                and following[0].value in {"#>", "#>>"}
                and following[1].ttype in Literal.String.Single
            ):
                path = following[1].value[1:-1].replace("''", "'")
                if (
                    path.startswith("{")
                    and path.endswith("}")
                    and "," not in path
                    and '"' not in path
                ):
                    selected.add(path[1:-1])
                else:
                    fields[relation] = None
            else:
                fields[relation] = None
    return fields


def record_relations(session, project_id, sql: str, refs, projection=None):
    if not active():
        return
    schemas = {
        name: [c["name"] for c in _COLUMNS[name]["columns"]] for name in refs if name in _COLUMNS
    }
    fields = referenced_fields(sql, schemas)
    sources = []
    for relation in sorted(schemas):
        selected = fields[relation]
        kind = _KIND.get(relation)
        by_kind = (
            {
                kind: None
                if selected is None
                else sorted(name for name in selected if not name.startswith("column:"))
            }
            if kind
            else {}
        )
        if relation in {"ontology_relationships", "graph_edges"}:
            # Endpoint names/types participate independently of edge properties.
            by_kind["entity"] = []
        if relation == "graph_projection":
            by_kind = {"entity": [], "relationship": []}
        sources.append(
            {
                "asset_kind": "sql_relation",
                "asset_id": str(project_id),
                "properties": [],
                "sql_scope": {
                    "relation": relation,
                    "branch": str(current_project_branch_id())
                    if current_project_branch_id()
                    else None,
                    "projection": str(projection.id) if projection else None,
                    "fields": by_kind,
                },
            }
        )
    record_sources(session, project_id, sources)


def _selected_inputs(session, tables, sql, transaction_overrides):
    """Each table with its resolved transaction and the columns ``sql`` reads."""
    from backend.core.tables.duckdb.session import _resolve_transaction_for_register
    from backend.core.tables.ingestion.column_schema import is_internal_column

    transactions = {
        table.id: _resolve_transaction_for_register(session, table, transaction_overrides)
        for table in tables
    }
    fields = referenced_fields(
        sql,
        {
            table.pg_table_name: [str(c["name"]) for c in transactions[table.id].schema_snapshot]
            for table in tables
        },
    )
    selected = []
    for table in tables:
        transaction = transactions[table.id]
        names = fields[table.pg_table_name]
        columns = (
            [
                str(c["name"])
                for c in transaction.schema_snapshot
                if not is_internal_column(str(c["name"]))
            ]
            if names is None
            else sorted(names)
        )
        selected.append((table, transaction, columns))
    return selected


def query_agent_tables(
    session,
    tables,
    user,
    sql,
    *,
    source_sql,
    transaction_overrides,
    derived_inputs=None,
    max_rows=None,
):
    """Run agent SQL over tables admitted for the ``agent`` operation.

    Current tables, and every table a pipeline step reads, go through the
    pinned reader, which refuses any table, column or row whose agent
    requirement the person does not meet. A person's historical checkout
    outside a pipeline step cannot be pinned when its snapshot predates row
    evidence, so each table and selected column is admitted for the agent on
    the current table first, and the snapshot is then read under the person's
    read scope.

    ``derived_inputs``, when given, collects what a saved result must inherit
    (see :func:`query_table_sql`). A historical checkout read outside a pipeline
    step has no row floors to collect, so saving one is refused. ``max_rows``
    bounds the result fetch without changing which source rows are admitted.
    """
    if active() or not transaction_overrides:
        return query_table_sql(
            session,
            tables,
            user,
            sql,
            source_sql=source_sql,
            transaction_overrides=transaction_overrides,
            derived_inputs=derived_inputs,
            max_rows=max_rows,
        )
    if derived_inputs is not None:
        raise PermissionError(
            "A result read from a historical table checkout cannot be saved with its "
            "row requirements. Check out the current version to save it."
        )
    from backend.core.tables.access.selected_stream import open_governed_table_selection
    from backend.core.tables.duckdb import query_multi_table_arrow

    for table, _, columns in _selected_inputs(
        session, tables, source_sql or sql, transaction_overrides
    ):
        with open_governed_table_selection(
            session, table, user, columns=columns, operation=AGENT_OPERATION, limit=0
        ):
            pass
    return query_multi_table_arrow(
        session, sql, tables, transaction_overrides=transaction_overrides, max_rows=max_rows
    )


def query_table_sql(
    session,
    tables,
    user,
    sql,
    *,
    source_sql=None,
    transaction_overrides=None,
    derived_inputs=None,
    max_rows=None,
):
    """Stage the same authenticated selected columns used by the actual SQL.

    The result goes to an agent, so every input is admitted for the ``agent``
    operation: a table, column or row whose agent requirement the person does
    not meet is refused rather than read.

    ``derived_inputs``, when a list, receives one entry per table with the
    selected columns and every per-operation requirement of the rows actually
    read, which :func:`inherit_derived_table` applies to a saved result.
    """
    import uuid

    import pyarrow as pa

    from backend.core.tables.access.pinned_selection import open_pinned_selection
    from backend.core.tables.duckdb.registered import query_registered_arrow_inputs

    selected_inputs = _selected_inputs(session, tables, source_sql or sql, transaction_overrides)

    def inputs():
        for table, transaction, selected in selected_inputs:
            floors: dict[str, set[str]] = {}
            if derived_inputs is not None:
                derived_inputs.append(
                    {"source": str(table.id), "columns": list(selected), "tuples": floors}
                )
            with open_pinned_selection(
                session,
                table,
                user,
                columns=selected,
                operation=AGENT_OPERATION,
                transaction_id=transaction.id,
            ) as selection:
                marker = "__lodge_count_" + uuid.uuid4().hex
                schema = (
                    pa.schema([selection.physical_schema.field(name) for name in selected])
                    if selected
                    else pa.schema([(marker, pa.int8())])
                )

                def batches():
                    for batch in selection:
                        floors.setdefault("read", set()).update(map(str, batch.tuple_ids))
                        for op, values in batch.operation_tuple_ids.items():
                            floors.setdefault(op, set()).update(map(str, values))
                        values = (
                            batch.values
                            if selected
                            else pa.table(
                                {marker: pa.array([0] * batch.source_rows.num_rows, type=pa.int8())}
                            )
                        )
                        yield from values.to_batches()

                yield table.pg_table_name, pa.RecordBatchReader.from_batches(schema, batches())

    result = query_registered_arrow_inputs(sql, inputs(), max_rows=max_rows)
    # Persist authenticated legacy row stamps and any new canonical column tuple.
    session.commit()
    return result


def inherit_derived_table(session, project_id, destination, derived_inputs) -> None:
    """Give a table saved from agent SQL every requirement of what it read.

    The output cannot be mapped back to input cells, so each input's table,
    selected-column and read-row floors become whole-table requirements of the
    destination, per operation. Runs before the destination is committed.
    """
    import json

    from sqlalchemy import text

    session.execute(
        text("SELECT lodge_inherit_derived_table(:p,:d,CAST(:sources AS jsonb))"),
        {
            "p": project_id,
            "d": destination.id,
            "sources": json.dumps(
                [
                    {
                        "source": entry["source"],
                        "columns": entry["columns"],
                        "tuples": {op: sorted(values) for op, values in entry["tuples"].items()},
                    }
                    for entry in derived_inputs
                ]
            ),
        },
    )
    session.refresh(destination)


def record_catalog(session, tool, scope):
    if not active():
        return
    from sqlmodel import select

    from backend.core.agent.authorized_tools import agent_principal
    from backend.core.tables.access.pinned_selection import open_pinned_selection
    from backend.models.tables.data_tables import DataTable

    caller = agent_principal(session, tool._user_id, tool._auth_user)
    if scope != "graph":
        listed = {table["id"] for table in tool._tables_meta}
        for table in session.scalars(
            select(DataTable).where(
                DataTable.project_id == tool._project_id,
                DataTable.status == "active",
                DataTable.archived_at.is_(None),
            )
        ):
            if str(table.id) not in listed:
                continue
            with open_pinned_selection(
                session,
                table,
                caller,
                transaction_id=table.live_transaction_id,
                columns=[],
                operation=AGENT_OPERATION,
            ) as selected:
                for _ in selected:
                    pass
    if scope != "tables":
        record_relations(
            session,
            tool._project_id,
            "SELECT count(*) FROM ontology_entities",
            set(ENTITY_RELATIONS),
        )
