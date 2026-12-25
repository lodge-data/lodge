"""Write the source-oriented matrix used by large cohort reads."""

from __future__ import annotations

import io
from typing import Any, Sequence

from sqlalchemy import text

from backend.core.io.postgres_copy import copy_buffer_into
from backend.modules.ontology.timeseries.cache_source import ChunkGather
from backend.modules.ontology.timeseries.cache_write import (
    _NULL,
    _array_literal,
    _copy_escape,
    _identity_value,
    _render_values,
)

_COPY_COLUMNS = (
    "tenant_id",
    "created_at",
    "updated_at",
    "source_ref_id",
    "timestamp_column",
    "definition_fingerprint",
    "entity_id",
    "mapping_id",
    "source_transaction_id",
    "observed_at",
    "property_names",
    "value_types",
    "value_number",
    "value_string",
    "value_boolean",
    "value_datetime",
)
_MATRIX_TYPES = ("value_number", "value_string", "value_boolean", "value_datetime")


def _matrix_literal(rows: Sequence[str]) -> str:
    """A ``[property][timestamp]`` array literal.

    A source with no points in the table has an empty row per property, and
    Postgres refuses ``{{},{}}`` for a two-dimensional array (a sub-array
    needs at least one element), which failed the whole materialization. A
    matrix of only empty rows is the empty array; readers walk the source's
    timestamps, of which there are none, so they never index it.
    """

    if all(row == "{}" for row in rows):
        return "{}"
    return "{" + ",".join(rows) + "}"


def rebuild_source_matrix_cache(
    session: Any,
    *,
    datatable: Any,
    sources: Sequence[Any],
    definitions: Sequence[Any],
    tenant_id: Any,
    now: Any,
    table: Any,
    prepared: Any,
) -> int:
    """COPY one aligned property matrix per non-empty normalized source bucket."""

    if not sources or not definitions:
        return 0
    definitions = sorted(definitions, key=lambda item: item.property_name)
    if prepared is None:
        order, starts, ends, timestamp_literals = [], [], [], []
        group_of_key: dict[tuple[Any, ...], int] = {}
    else:
        order, starts, ends, group_of_key, timestamp_literals = prepared
    present = set(table.schema.names)
    lowered = {name.casefold(): name for name in present}
    groups = {source.id: group_of_key.get(_identity_value(source)) for source in sources}
    session.execute(
        text(
            """
            DELETE FROM entity_timeseries_source_cache
            WHERE source_ref_id = ANY(CAST(:source_ids AS uuid[]))
              AND timestamp_column = :timestamp_column
            """
        ),
        {
            "source_ids": list(groups),
            "timestamp_column": definitions[0].timestamp_column,
        },
    )
    matrices: dict[Any, dict[str, list[str]]] = {
        source.id: {name: [] for name in _MATRIX_TYPES} for source in sources
    }
    for definition in definitions:
        resolved = (
            definition.value_column
            if definition.value_column in present
            else lowered.get(definition.value_column.casefold())
        )
        if resolved is None:
            raise ValueError(
                f"Time-series matrix source is missing column: {definition.value_column}"
            )
        # See cache_write.rebuild_cache_for_refs: this runs once per page of
        # sources, so combine_chunks() here would re-copy the whole source
        # column on every page. ChunkGather costs only each source's own rows.
        values = ChunkGather(table.column(resolved))
        for source in sources:
            group = groups[source.id]
            if group is None:
                for matrix_type in _MATRIX_TYPES:
                    matrices[source.id][matrix_type].append(_array_literal([]))
                continue
            start, end = starts[group], ends[group]
            rendered = _render_values(values.take(order[start:end]), definition.value_type)
            nulls = _array_literal(["NULL"] * int(end - start))
            for matrix_type in _MATRIX_TYPES:
                matrices[source.id][matrix_type].append(
                    rendered[matrix_type] if rendered[matrix_type] != _NULL else nulls
                )

    stamp = now.isoformat(sep=" ")
    property_names = _render_values(
        [definition.property_name for definition in definitions], "string"
    )["value_string"]
    value_types = _render_values([definition.value_type for definition in definitions], "string")[
        "value_string"
    ]
    lines = io.StringIO()
    written = 0
    for source in sources:
        group = groups[source.id]
        fields = (
            _NULL if tenant_id is None else str(tenant_id),
            stamp,
            stamp,
            str(source.id),
            _copy_escape(definitions[0].timestamp_column),
            source.definition_fingerprint,
            str(source.entity_id),
            str(source.mapping_id),
            str(datatable.live_transaction_id),
            _copy_escape(_array_literal([]) if group is None else timestamp_literals[group]),
            _copy_escape(property_names),
            _copy_escape(value_types),
            *(
                _copy_escape(_matrix_literal(matrices[source.id][matrix_type]))
                for matrix_type in _MATRIX_TYPES
            ),
        )
        lines.write("\t".join(fields) + "\n")
        written += 1
    if not written:
        return 0
    lines.seek(0)
    raw = session.connection().connection.dbapi_connection
    if raw is None:
        raise RuntimeError("time-series matrix build requires a live DBAPI connection")
    cursor = raw.cursor()
    try:
        copy_buffer_into(
            cursor,
            table_sql="entity_timeseries_source_cache",
            column_sql=", ".join(_COPY_COLUMNS),
            buffer=lines,
        )
    finally:
        cursor.close()
    return written


__all__ = ["rebuild_source_matrix_cache"]
