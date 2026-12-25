"""Join shape of one native relationship mapping, and the targets it misses.

The native aggregate pass joins source rows to their resolved targets and
writes an edge only where a target exists. The rows that found no target used
to vanish; ``record_native_unresolved_targets`` counts them with the same
join the edge build uses, so the run reports them instead of a clean zero.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.materialization.native_operation import (
    NativeOperation,
    execute_native,
    run_native,
)
from backend.modules.ontology.tabular_mapping.materialization.native_relationship_sql import (
    join_columns,
    valid_identity,
)
from backend.modules.ontology.tabular_mapping.materialization.native_source_fanout import (
    FAN_COLUMN,
    fanned_source_relation,
)
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionStore,
    quote,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.unresolved_targets_tally import (
    MAX_UNRESOLVED_TARGET_SAMPLE,
)
from backend.modules.ontology.tabular_mapping.source_value_format import is_fanned


@dataclass(frozen=True)
class NativeMappingJoin:
    """How one relationship mapping's source rows meet their targets."""

    source_relation: str
    entity_join: str
    target_table: str
    target_join: str
    target_present: str
    source_columns: tuple[str, ...]


def register_superseded_rows(
    store: NativeReductionStore, *, ordinal: int, positions: Collection[int]
) -> str | None:
    """Stage one mapping's superseded source positions as a local DuckDB table."""

    if not positions:
        return None
    import pyarrow as pa

    table = f"lodge_superseded_rows_{ordinal}"
    arrow = pa.table({"position": pa.array(sorted(positions), type=pa.int64())})
    store.connection.register("lodge_superseded_arrow", arrow)
    try:
        execute_native(
            store,
            NativeOperation.RELATIONSHIP_SUPERSEDED_ROWS,
            f"CREATE OR REPLACE TABLE {table} AS SELECT position FROM lodge_superseded_arrow",
        )
    finally:
        store.connection.unregister("lodge_superseded_arrow")
    return table


def native_mapping_join(
    store: NativeReductionStore,
    *,
    ordinal: int,
    resolved: _ResolvedRelationshipMapping,
    validation: MappingValidation,
    superseded_rows: str | None = None,
) -> NativeMappingJoin:
    """How one mapping's source rows meet their targets.

    ``superseded_rows`` names a table of source positions a single-valued
    relationship must skip because a later row of the same entity and
    interval names its current target.
    """
    rel = resolved.relationship
    is_join = resolved.join_targets is not None
    fanned = is_fanned(rel)
    # A fanned mapping reads a relation standing in for the source, one row per
    # array element, so the join below is an ordinary equality on the element
    # column. Every other column survives the fan, which is what keeps the
    # entity identity join working on the same alias.
    source_columns = (FAN_COLUMN,) if fanned else tuple(rel["source_columns"])
    if is_join:
        target_present = "target.target_entity_id IS NOT NULL"
    elif fanned:
        # The fan already dropped every element that names nothing.
        target_present = "TRUE"
    else:
        target_present = valid_identity("source", rel["source_columns"], False, store)
    source_relation = fanned_source_relation(rel["source_columns"][0]) if fanned else "lodge_source"
    if superseded_rows is not None:
        source_relation = (
            f"(SELECT * FROM {source_relation} kept WHERE NOT EXISTS ("
            f"SELECT 1 FROM {superseded_rows} superseded "
            'WHERE superseded.position = kept."__lodge_prepare_ordinal"))'
        )
    return NativeMappingJoin(
        source_relation=source_relation,
        entity_join=join_columns("source", "entity", validation.identity_columns),
        target_table=f"lodge_join_targets_{ordinal}" if is_join else f"lodge_targets_{ordinal}",
        target_join=(
            'source."__lodge_prepare_ordinal" = target.row_index'
            if is_join
            else join_columns("source", "target", source_columns)
        ),
        target_present=target_present,
        source_columns=source_columns,
    )


def record_native_unresolved_targets(
    store: NativeReductionStore,
    *,
    ordinal: int,
    resolved: _ResolvedRelationshipMapping,
    validation: MappingValidation,
    result: MaterializedRows,
    superseded_rows: str | None = None,
) -> None:
    """Count this attempt's (entity, target) references that found no target.

    The native pass recomputes every attempt, so the count is per attempt
    (``UnresolvedTargetTally.pass_count``), never added to the resumable ledger.
    """

    rel = resolved.relationship
    relationship_type = str(rel["relationship_type"])
    target_columns = [str(column) for column in rel["target_identity_columns"]]
    if resolved.join_targets is not None:
        count, samples = _join_unresolved(resolved, target_columns)
    else:
        count, samples = _direct_unresolved(
            store,
            join=native_mapping_join(
                store,
                ordinal=ordinal,
                resolved=resolved,
                validation=validation,
                superseded_rows=superseded_rows,
            ),
            target_columns=target_columns,
        )
    result.unresolved_targets.pass_count += count
    for identity in samples:
        result.unresolved_targets.sample(
            relationship_type=relationship_type, target_identity=identity
        )


def _direct_unresolved(
    store: NativeReductionStore,
    *,
    join: NativeMappingJoin,
    target_columns: list[str],
) -> tuple[int, list[dict[str, Any]]]:
    values = ", ".join(f"source.{quote(column)}" for column in join.source_columns)
    missing = f"""
        FROM {join.source_relation} source
        JOIN lodge_source_entities entity ON {join.entity_join}
        LEFT JOIN {join.target_table} target ON {join.target_join}
        WHERE {join.target_present} AND target.target_entity_id IS NULL
    """
    count = execute_native(
        store,
        NativeOperation.RELATIONSHIP_UNRESOLVED_TARGETS,
        f"SELECT count(DISTINCT (entity.row_key, {values})) {missing}",
    ).fetchone()[0]
    if not count:
        return 0, []
    rows = execute_native(
        store,
        NativeOperation.RELATIONSHIP_UNRESOLVED_TARGETS,
        f"SELECT DISTINCT {values} {missing} LIMIT {MAX_UNRESOLVED_TARGET_SAMPLE}",
    ).fetchall()
    return int(count), [dict(zip(target_columns, row, strict=True)) for row in rows]


def _join_unresolved(
    resolved: _ResolvedRelationshipMapping, target_columns: list[str]
) -> tuple[int, list[dict[str, Any]]]:
    cursor = resolved.join_targets
    assert cursor is not None
    rel_index = cursor.rel_index
    missing = """
        FROM matched
        LEFT JOIN target_entities target
          ON target.rel_index = matched.rel_index
         AND target.identity_hash = matched.identity_hash
        WHERE matched.rel_index = ? AND target.entity_id IS NULL
    """
    count = run_native(
        NativeOperation.RELATIONSHIP_UNRESOLVED_TARGETS,
        lambda: cursor.store.execute_guarded(
            f"SELECT count(DISTINCT (matched.row_index, matched.identity_hash)) {missing}",
            [rel_index],
        ).fetchone()[0],
    )
    if not count:
        return 0, []
    rows = run_native(
        NativeOperation.RELATIONSHIP_UNRESOLVED_TARGETS,
        lambda: cursor.store.execute_guarded(
            f"SELECT DISTINCT matched.identity_json {missing} LIMIT {MAX_UNRESOLVED_TARGET_SAMPLE}",
            [rel_index],
        ).fetchall(),
    )
    samples = []
    for (identity_json,) in rows:
        loaded = json.loads(identity_json)
        samples.append({column: loaded.get(column) for column in target_columns})
    return int(count), samples


__all__ = [
    "NativeMappingJoin",
    "native_mapping_join",
    "record_native_unresolved_targets",
    "register_superseded_rows",
]
