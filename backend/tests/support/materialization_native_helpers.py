"""Shared Arrow-backed row source for materialization preparation tests."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource


def native_source(table: Any, *, stage_timings: Any = None) -> RowSource:
    rows = table.to_pylist()
    return RowSource(
        count=len(rows),
        columns=table.column_names,
        factory=lambda: iter(rows),
        columns_factory=lambda columns: iter(
            [tuple(row.get(column) for column in columns) for row in rows]
        ),
        arrow_columns_factory=lambda columns: iter([table.select(columns)]),
        take=lambda positions: [rows[position] for position in sorted(set(positions))],
        stage_timings=stage_timings,
    )


__all__ = ["native_source"]
