"""Suggest where a derived property's values come from, for an admin to confirm.

Lodge never writes through a guess: write-back through a transform needs the
source column, and the value map when the transform rewrites values, declared
in the mapping's settings. This proposes both from evidence. It samples rows
of the mapping's table, follows each row's stored lineage down to the synced
rows it was built from, and pairs the mapped value with every cell of those
rows. A column is suggested when one source value stands behind each Lodge
value (and different Lodge values behind different source values); the pairs
it observed are returned with it so the admin sees exactly why.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.core.tables.storage.tiered_read import open_row_stream
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.source_writeback.cells import _Walk
from backend.modules.ontology.source_writeback.configure import mapped_properties
from backend.modules.ontology.source_writeback.readiness import source_tables, target_read_only
from backend.modules.ontology.source_writeback.settings import value_key
from backend.modules.ontology.tabular_mapping.common import _json_safe_scalar

#: Mapping-table rows sampled for one suggestion.
SAMPLE_ROWS = 200
#: Share of observed pairs that must agree with the suggested map.
MIN_AGREEMENT = 0.95
#: Rows per value a column must show when its values do not spell the Lodge values.
MIN_REPETITION = 3.0


@dataclass(frozen=True)
class Suggestion:
    datatable_id: uuid.UUID
    table_name: str
    column: str
    #: Lodge value -> source value; empty when the transform keeps values as they are.
    inverse_values: dict[str, str]
    #: Every (Lodge value, source value, rows) pair observed for this column.
    observed: list[tuple[str, str, int]]
    agreement: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "datatable_id": str(self.datatable_id),
            "table_name": self.table_name,
            "column": self.column,
            "inverse_values": self.inverse_values,
            "observed": [
                {"lodge_value": lodge, "source_value": source, "rows": rows}
                for lodge, source, rows in self.observed
            ],
            "agreement": round(self.agreement, 4),
        }


def _sample(session: Session, table: DataTable) -> list[dict[str, Any]]:
    with open_row_stream(
        session, table, limit=SAMPLE_ROWS, include_internal_columns=True
    ) as stream:
        return [
            {name: _json_safe_scalar(value) for name, value in row.items()}
            for batch in stream.iter_batches()
            for row in batch
        ]


def _pairs(
    session: Session, mapping: TabularOntologyMapping, table: DataTable, column: str
) -> tuple[dict[tuple[uuid.UUID, str], Counter[tuple[str, str]]], dict[uuid.UUID, DataTable]]:
    pairs: dict[tuple[uuid.UUID, str], Counter[tuple[str, str]]] = defaultdict(Counter)
    walk = _Walk(session, mapping.project_id)
    tables: dict[uuid.UUID, DataTable] = {}
    for row in _sample(session, table):
        lodge = value_key(row.get(column))
        if not lodge:
            continue
        terminal, reason = walk.terminal_rows(row, None)
        if reason is not None:
            continue
        for source_table, _snapshot, source_row in terminal:
            tables[source_table.id] = source_table
            for name, value in source_row.items():
                if is_internal_column(name):
                    continue
                pairs[(source_table.id, name)][(lodge, value_key(value))] += 1
    return pairs, tables


def _judge(counter: Counter[tuple[str, str]]) -> tuple[float, dict[str, str]] | None:
    by_lodge: dict[str, Counter[str]] = defaultdict(Counter)
    for (lodge, source), rows in counter.items():
        by_lodge[lodge][source] += rows
    best = {lodge: sources.most_common(1)[0] for lodge, sources in by_lodge.items()}
    if any(not source for source, _rows in best.values()):
        return None
    chosen = [source for source, _rows in best.values()]
    if len(set(chosen)) != len(chosen):
        return None
    total = sum(counter.values())
    agreement = sum(rows for _source, rows in best.values()) / total if total else 0.0
    return agreement, {lodge: source for lodge, (source, _rows) in best.items()}


def _resembles(lodge: str, source: str) -> bool:
    """Whether one value contains the other, ignoring case."""
    left, right = lodge.casefold(), source.casefold()
    return left in right or right in left


def _evidence(counter: Counter[tuple[str, str]], mapped: dict[str, str]) -> tuple[float, float]:
    """How much the pairs look like one value rewritten: resemblance share, and repetition.

    A unique column (a key, a name) pairs perfectly with anything in a small
    sample, so agreement alone proves nothing. A real source column either
    spells the Lodge values or repeats each value across many rows.
    """
    total = sum(counter.values())
    resembling = sum(rows for (lodge, source), rows in counter.items() if _resembles(lodge, source))
    return (resembling / total if total else 0.0), (total / len(mapped) if mapped else 0.0)


def suggest_sources(
    session: Session, mapping: TabularOntologyMapping, property_name: str
) -> list[dict[str, Any]]:
    """Per synced table, the best-supported source column for ``property_name``."""
    column = mapped_properties(mapping).get(property_name)
    table = visible_scoped_row_or_none(session, DataTable, mapping.datatable_id)
    if column is None or table is None:
        return []
    if table.connector_config_id is not None:
        meta = source_tables(session, mapping.project_id, {table.id})
        if target_read_only(meta.get(table.id), column) is not None:
            return []
        # Read straight from a synced table: the mapped column is the source.
        return [Suggestion(table.id, table.display_name, column, {}, [], 1.0).as_dict()]
    pairs, tables = _pairs(session, mapping, table, column)
    meta = source_tables(session, mapping.project_id, set(tables))
    ranked: dict[uuid.UUID, tuple[tuple[float, float, float], Suggestion]] = {}
    for (table_id, name), counter in pairs.items():
        if target_read_only(meta.get(table_id), name) is not None:
            continue
        judged = _judge(counter)
        if judged is None or judged[0] < MIN_AGREEMENT:
            continue
        agreement, mapped = judged
        resemblance, repetition = _evidence(counter, mapped)
        if resemblance == 0.0 and repetition < MIN_REPETITION:
            continue
        rewrites = any(lodge != source for lodge, source in mapped.items())
        suggestion = Suggestion(
            datatable_id=table_id,
            table_name=tables[table_id].display_name,
            column=name,
            # A declared map names every value, unchanged ones included.
            inverse_values=dict(sorted(mapped.items())) if rewrites else {},
            observed=sorted(
                ((lodge, source, rows) for (lodge, source), rows in counter.items()),
                key=lambda item: (-item[2], item[0], item[1]),
            ),
            agreement=agreement,
        )
        rank = (resemblance, agreement, repetition)
        if table_id not in ranked or rank > ranked[table_id][0]:
            ranked[table_id] = (rank, suggestion)
    chosen = sorted((item for _rank, item in ranked.values()), key=lambda item: item.table_name)
    return [item.as_dict() for item in chosen]


__all__ = ["MIN_AGREEMENT", "MIN_REPETITION", "SAMPLE_ROWS", "suggest_sources"]
