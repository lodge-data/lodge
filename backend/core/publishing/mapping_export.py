"""Read a mapping-backed network's tables as the publisher may export them.

A publication carries its snapshot to readers outside the source's access
rules, so its content is an export. A mapping-backed network snapshot reads
rows and columns of its node and edge tables, and those reads must honour the
tables' export rules, not only their read rules. Each table goes through the
canonical export selection: a readable column with an export restriction
refuses the publication, and rows the publisher may not export are not part of
the snapshot.

The read and embed requirements of every exported row are returned as release
evidence. A public embed of the publication later checks that its anonymous
reader meets every one of them before serving the frozen rows.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.network.mappings.core import QueryRunner
from backend.core.tables.duckdb.binds import named_to_positional_binds
from backend.core.tables.duckdb.session import open_duckdb_arrow_session
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.export_admission import open_table_export

if TYPE_CHECKING:
    import pyarrow as pa

#: Payload key holding the requirements of the rows a mapping snapshot froze.
RELEASE_EVIDENCE_KEY = "release_evidence"


@dataclass(frozen=True)
class ExportedMappingTables:
    """A query runner over exported rows and the requirements those rows carry."""

    run: QueryRunner
    read_tuple_ids: frozenset[uuid.UUID]
    embed_tuple_ids: frozenset[uuid.UUID]

    def evidence(self) -> dict[str, list[str]]:
        return {
            "read": sorted(str(value) for value in self.read_tuple_ids),
            "embed": sorted(str(value) for value in self.embed_tuple_ids),
        }


def _exported_table(
    session: Session, table: DataTable, actor: AuthUser
) -> tuple[pa.Table, frozenset[uuid.UUID], frozenset[uuid.UUID]]:
    import pyarrow as pa

    from backend.core.tables.access.governor import ReadGovernor
    from backend.core.tables.ingestion.column_schema import is_internal_column

    read_tuples: set[uuid.UUID] = set()
    embed_tuples: set[uuid.UUID] = set()
    values: list[pa.Table] = []
    with open_table_export(session, table, actor) as selection:
        for batch in selection:
            values.append(batch.values)
            read_tuples.update(batch.tuple_ids)
            embed_tuples.update(batch.operation_tuple_ids.get("embed", frozenset()))
        physical_schema = selection.physical_schema
    if values:
        return pa.concat_tables(values), frozenset(read_tuples), frozenset(embed_tuples)
    # No exportable rows: register the admitted columns with no values so the
    # snapshot SQL still binds and returns an empty graph.
    declared = [
        str(column["name"])
        for column in table.columns or []
        if not is_internal_column(str(column["name"]))
    ]
    admitted = ReadGovernor.for_table(session, table).visible_columns(declared)
    fields = [physical_schema.field(name) for name in admitted if name in physical_schema.names]
    return pa.schema(fields).empty_table(), frozenset(), frozenset()


@contextmanager
def open_exported_mapping_tables(
    session: Session, tables: Sequence[DataTable], actor: AuthUser
) -> Iterator[ExportedMappingTables]:
    """Register each table's exportable rows and columns for the snapshot SQL.

    Raises the export admission's 403/409 refusal instead of dropping a
    restricted column.
    """
    unique = list({table.id: table for table in tables}.values())
    if not unique:
        raise ValueError("A mapping snapshot reads at least one table")
    read_tuples: set[uuid.UUID] = set()
    embed_tuples: set[uuid.UUID] = set()
    registered: list[tuple[DataTable, pa.Table]] = []
    for table in unique:
        arrow, table_read, table_embed = _exported_table(session, table, actor)
        registered.append((table, arrow))
        read_tuples.update(table_read)
        embed_tuples.update(table_embed)
    first_table, first_arrow = registered[0]
    with open_duckdb_arrow_session(first_table.pg_table_name, first_arrow) as duck:
        for table, arrow in registered[1:]:
            duck.register_arrow(table.pg_table_name, arrow)
        aliases = {table.id: table.pg_table_name for table in unique}

        def run(dt: DataTable, sql: str, binds: dict[str, Any]) -> list[dict[str, Any]]:
            if aliases.get(dt.id) != dt.pg_table_name:
                raise ValueError("The snapshot may only read its exported mapping tables")
            duck_sql, positional = named_to_positional_binds(sql, binds)
            return duck.query(duck_sql, positional).rows

        yield ExportedMappingTables(run, frozenset(read_tuples), frozenset(embed_tuples))


__all__ = [
    "RELEASE_EVIDENCE_KEY",
    "ExportedMappingTables",
    "open_exported_mapping_tables",
]
