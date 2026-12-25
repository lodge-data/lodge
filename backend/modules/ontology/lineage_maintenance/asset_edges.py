"""Compaction helpers for redundant high-cardinality ontology lineage metadata."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.engine import CursorResult, Result
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql

# The twin probe guards the endpoint unique constraint, which keys on the stored
# ``project_branch_id`` label (NULLs not distinct). It therefore compares labels
# exactly: no table is named, so two Main-owned rows with different labels (a
# merged member's row and a NULL row) are not treated as the same owner here.
_SAME_EDGE_LABEL_SQL = same_scope_sql("twin.project_branch_id", "edge.project_branch_id")


def _affected_rows(result: Result[Any]) -> int:
    return cast(CursorResult[Any], result).rowcount


@dataclass(frozen=True)
class TabularEntityLineageCompactionResult:
    candidate_rows: int
    rows_compacted: int
    batches: int
    dry_run: bool


def compact_tabular_entity_lineage_envelopes(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    dry_run: bool = False,
    batch_size: int = 50_000,
    max_batches: int | None = None,
) -> TabularEntityLineageCompactionResult:
    """Drop redundant per-row envelopes from DATATABLE -> ENTITY lineage edges.

    Tabular entity lineage already stores the source asset, source row locator,
    output entity, emitter columns, actor, mapping id, materialization run id,
    and entity type outside the canonical envelope. Keeping the full envelope
    on every row duplicates those same values across hundreds of thousands or
    millions of rows and makes the lineage table scale with JSON overhead
    instead of evidence cardinality.
    """

    normalized_batch_size = max(1, int(batch_size))
    params = {
        "tenant_id": tenant_id,
        "tenant_filter_enabled": tenant_id is not None,
        "project_id": project_id,
        "project_filter_enabled": project_id is not None,
        "batch_size": normalized_batch_size,
    }
    candidate_rows = int(
        session.execute(text(_TABULAR_ENTITY_LINEAGE_ENVELOPE_COUNT_SQL), params).scalar() or 0
    )
    if dry_run or candidate_rows == 0:
        return TabularEntityLineageCompactionResult(
            candidate_rows=candidate_rows,
            rows_compacted=0,
            batches=0,
            dry_run=dry_run,
        )

    rows_compacted = 0
    batches = 0
    while max_batches is None or batches < max_batches:
        batch_rows = int(
            session.execute(text(_TABULAR_ENTITY_LINEAGE_ENVELOPE_UPDATE_SQL), params).scalar() or 0
        )
        if batch_rows == 0:
            break
        rows_compacted += batch_rows
        batches += 1
        if batch_rows < normalized_batch_size:
            break

    return TabularEntityLineageCompactionResult(
        candidate_rows=candidate_rows,
        rows_compacted=rows_compacted,
        batches=batches,
        dry_run=False,
    )


_TABULAR_ENTITY_LINEAGE_FILTER_SQL = """
    edge.upstream_kind = 'datatable'
    AND edge.downstream_kind = 'entity'
    AND edge.edge_type = 'produces'
    AND edge.locator IS NOT NULL
    AND edge.edge_metadata ? 'provenance_envelope'
    AND edge.edge_metadata ? 'mapping_id'
    AND edge.edge_metadata ? 'materialization_run_id'
    AND edge.edge_metadata ? 'entity_type'
    AND (
        :tenant_filter_enabled IS FALSE
        OR (
            (:tenant_id IS NULL AND edge.tenant_id IS NULL)
            OR edge.tenant_id = :tenant_id
        )
    )
    AND (
        :project_filter_enabled IS FALSE
        OR EXISTS (
            SELECT 1
            FROM data_tables table_asset
            WHERE table_asset.id = edge.upstream_id
              AND table_asset.project_id = :project_id
        )
    )
    """

_TABULAR_ENTITY_LINEAGE_ENVELOPE_COUNT_SQL = "\n".join(
    (
        """
    SELECT count(*)::bigint
    FROM asset_edges edge
    WHERE
    """,
        _TABULAR_ENTITY_LINEAGE_FILTER_SQL,
    )
)

_TABULAR_ENTITY_LINEAGE_ENVELOPE_UPDATE_SQL = "\n".join(
    (
        """
    WITH compactable AS (
        SELECT edge.ctid
        FROM asset_edges edge
        WHERE
    """,
        _TABULAR_ENTITY_LINEAGE_FILTER_SQL,
        """
        ORDER BY edge.id
        LIMIT :batch_size
    ),
    updated AS (
        UPDATE asset_edges edge
        SET edge_metadata = NULLIF(edge.edge_metadata - 'provenance_envelope', '{}'::jsonb)
        FROM compactable
        WHERE edge.ctid = compactable.ctid
        RETURNING 1
    )
    SELECT count(*)::bigint
    FROM updated
    """,
    )
)


@dataclass(frozen=True)
class TabularLineageSnapshotFoldResult:
    pinned_edges: int
    datatables: int
    batches: int
    pins_written: int
    edges_folded: int
    edges_rewritten: int
    provenance_repointed: int
    corrections_repointed: int
    dry_run: bool


#: A snapshot pin is a transaction id. Rows whose pin is not a uuid are left as
#: they are, so a malformed legacy locator cannot abort a fold. COALESCE keeps
#: an unpinned edge false, not NULL, so it sorts first as the kept edge.
_UUID_PATTERN = "'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'"
_PINNED_SQL = f"COALESCE(edge.locator->>'transaction_id' ~* {_UUID_PATTERN}, false)"
_ROW_EDGE_SQL = (
    "edge.upstream_kind = 'datatable' AND edge.downstream_kind = 'entity' "
    "AND edge.edge_type = 'produces'"
)


def fold_tabular_lineage_snapshots(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    datatable_id: uuid.UUID | None = None,
    dry_run: bool = False,
    entities_per_batch: int = 2_000,
    max_batches: int | None = None,
    on_batch: Callable[[], None] | None = None,
) -> TabularLineageSnapshotFoldResult:
    """Fold snapshot-pinned DATATABLE -> ENTITY row edges into one edge plus pins.

    Row lineage used to pin each source snapshot's transaction into the edge
    locator, so every re-ingest wrote another edge for each row it still
    held. For every (tenant, branch, table, entity, row locator) this keeps
    one edge, preferring an existing unpinned edge and otherwise the oldest
    pinned one with the pin removed from its locator, records every folded
    snapshot in ``asset_edge_snapshots`` with the attribution its edge held,
    re-points unit provenance and corrections at the kept edge, and only then
    deletes the folded edges. Nothing an edge recorded is dropped.

    Each batch covers whole groups: every edge between one table and a bounded
    set of entities. ``on_batch`` runs after each batch (the CLI commits there),
    so an interrupted fold resumes from the edges still pinned.
    """

    params = {
        "tenant_id": tenant_id,
        "tenant_filter": tenant_id is not None,
        "datatable_id": datatable_id,
        "datatable_filter": datatable_id is not None,
    }
    scope = (
        "(:tenant_filter IS FALSE OR edge.tenant_id = :tenant_id) "
        "AND (:datatable_filter IS FALSE OR edge.upstream_id = :datatable_id)"
    )
    tables = session.execute(
        text(
            f"SELECT edge.upstream_id, count(*) FROM asset_edges edge "
            f"WHERE {_ROW_EDGE_SQL} AND {_PINNED_SQL} AND {scope} "
            "GROUP BY edge.upstream_id ORDER BY edge.upstream_id"
        ),
        params,
    ).all()
    pinned_edges = sum(int(count) for _table, count in tables)
    totals = dict.fromkeys(
        (
            "batches",
            "pins_written",
            "edges_folded",
            "edges_rewritten",
            "provenance_repointed",
            "corrections_repointed",
        ),
        0,
    )
    if not dry_run:
        size = max(1, int(entities_per_batch))
        for table_id, _count in tables:
            entity_ids = list(
                session.execute(
                    text(
                        f"SELECT DISTINCT edge.downstream_id FROM asset_edges edge "
                        f"WHERE {_ROW_EDGE_SQL} AND edge.upstream_id = :table_id "
                        f"AND {_PINNED_SQL} AND {scope} ORDER BY edge.downstream_id"
                    ),
                    {**params, "table_id": table_id},
                ).scalars()
            )
            for start in range(0, len(entity_ids), size):
                if max_batches is not None and totals["batches"] >= max_batches:
                    break
                counts = _fold_batch(
                    session,
                    table_id=table_id,
                    entity_ids=entity_ids[start : start + size],
                    tenant_id=tenant_id,
                )
                for key, value in counts.items():
                    totals[key] += value
                totals["batches"] += 1
                if on_batch is not None:
                    on_batch()
    return TabularLineageSnapshotFoldResult(
        pinned_edges=pinned_edges,
        datatables=len(tables),
        dry_run=dry_run,
        **totals,
    )


def _fold_batch(
    session: Session,
    *,
    table_id: uuid.UUID,
    entity_ids: list[uuid.UUID],
    tenant_id: uuid.UUID | None,
) -> dict[str, int]:
    params = {
        "table_id": table_id,
        "entity_ids": entity_ids,
        "tenant_id": tenant_id,
        "tenant_filter": tenant_id is not None,
    }
    session.execute(text("DROP TABLE IF EXISTS lodge_lineage_fold"))
    session.execute(
        text(
            f"""
            CREATE TEMP TABLE lodge_lineage_fold ON COMMIT DROP AS
            WITH batch AS (
                SELECT edge.*, ({_PINNED_SQL}) AS pinned,
                       CASE WHEN {_PINNED_SQL} THEN edge.locator - 'transaction_id'
                            ELSE edge.locator END AS row_locator
                FROM asset_edges edge
                WHERE {_ROW_EDGE_SQL}
                  AND edge.upstream_id = :table_id
                  AND edge.downstream_id = ANY(CAST(:entity_ids AS uuid[]))
                  AND (:tenant_filter IS FALSE OR edge.tenant_id = :tenant_id)
            ),
            grouped AS (
                SELECT batch.*,
                       first_value(batch.id) OVER owner AS canonical_id,
                       bool_or(batch.pinned) OVER whole AS group_pinned
                FROM batch
                WINDOW whole AS (
                    PARTITION BY tenant_id, project_branch_id, downstream_id,
                                 row_locator, downstream_locator
                ),
                owner AS (whole ORDER BY pinned, created_at, id)
            )
            SELECT id, canonical_id, pinned, row_locator, tenant_id, locator,
                   edge_metadata, emitter_kind, model_id, conversation_id,
                   created_by, created_at
            FROM grouped WHERE group_pinned
            """
        ),
        params,
    )
    pins = _affected_rows(
        session.execute(
            text(
                f"""
            INSERT INTO asset_edge_snapshots (
                tenant_id, edge_id, transaction_id, materialization_run_id, edge_metadata,
                emitter_kind, model_id, conversation_id, created_by, created_at
            )
            SELECT fold.tenant_id, fold.canonical_id,
                   CAST(fold.locator->>'transaction_id' AS uuid),
                   CASE WHEN fold.edge_metadata->>'materialization_run_id' ~* {_UUID_PATTERN}
                        THEN CAST(fold.edge_metadata->>'materialization_run_id' AS uuid) END,
                   fold.edge_metadata, fold.emitter_kind, fold.model_id,
                   fold.conversation_id, fold.created_by, fold.created_at
            FROM lodge_lineage_fold fold
            WHERE fold.pinned
            ORDER BY fold.canonical_id, fold.created_at, fold.id
            ON CONFLICT (edge_id, transaction_id) DO NOTHING
            """
            )
        )
    )
    # Pins a folded edge already holds move with it; the cascade would drop them.
    pins += _affected_rows(
        session.execute(
            text(
                """
            INSERT INTO asset_edge_snapshots (
                tenant_id, edge_id, transaction_id, materialization_run_id, edge_metadata,
                emitter_kind, model_id, conversation_id, created_by, created_at
            )
            SELECT pin.tenant_id, fold.canonical_id, pin.transaction_id,
                   pin.materialization_run_id, pin.edge_metadata, pin.emitter_kind,
                   pin.model_id, pin.conversation_id, pin.created_by, pin.created_at
            FROM asset_edge_snapshots pin
            JOIN lodge_lineage_fold fold
              ON pin.edge_id = fold.id AND fold.id <> fold.canonical_id
            ON CONFLICT (edge_id, transaction_id) DO NOTHING
            """
            )
        )
    )
    provenance = _affected_rows(
        session.execute(
            text(
                "UPDATE asset_unit_provenance unit SET edge_id = fold.canonical_id "
                "FROM lodge_lineage_fold fold "
                "WHERE unit.edge_id = fold.id AND fold.id <> fold.canonical_id"
            )
        )
    )
    corrections = _affected_rows(
        session.execute(
            text(
                "UPDATE asset_edge_corrections correction SET edge_id = fold.canonical_id "
                "FROM lodge_lineage_fold fold "
                "WHERE correction.edge_id = fold.id AND fold.id <> fold.canonical_id"
            )
        )
    )
    folded = _affected_rows(
        session.execute(
            text(
                "DELETE FROM asset_edges edge USING lodge_lineage_fold fold "
                "WHERE edge.id = fold.id AND fold.id <> fold.canonical_id"
            )
        )
    )
    # A writer that committed the row edge after this batch read its group
    # leaves the kept edge pinned (its pins already recorded); the next fold
    # keeps the writer's edge and folds this one into it.
    rewritten = _affected_rows(
        session.execute(
            text(
                f"""
            UPDATE asset_edges edge SET locator = fold.row_locator,
                   updated_at = CURRENT_TIMESTAMP
            FROM lodge_lineage_fold fold
            WHERE edge.id = fold.id AND fold.id = fold.canonical_id AND fold.pinned
              AND NOT EXISTS (
                SELECT 1 FROM asset_edges twin
                WHERE twin.tenant_id IS NOT DISTINCT FROM edge.tenant_id
                  AND {_SAME_EDGE_LABEL_SQL}
                  AND twin.upstream_kind = edge.upstream_kind
                  AND twin.upstream_id = edge.upstream_id
                  AND twin.downstream_kind = edge.downstream_kind
                  AND twin.downstream_id = edge.downstream_id
                  AND twin.edge_type = edge.edge_type
                  AND twin.locator = fold.row_locator
                  AND twin.downstream_locator IS NOT DISTINCT FROM edge.downstream_locator
              )
            """
            )
        )
    )
    session.execute(text("DROP TABLE lodge_lineage_fold"))
    return {
        "pins_written": max(int(pins or 0), 0),
        "edges_folded": max(int(folded or 0), 0),
        "edges_rewritten": max(int(rewritten or 0), 0),
        "provenance_repointed": max(int(provenance or 0), 0),
        "corrections_repointed": max(int(corrections or 0), 0),
    }


__all__ = [
    "TabularEntityLineageCompactionResult",
    "TabularLineageSnapshotFoldResult",
    "compact_tabular_entity_lineage_envelopes",
    "fold_tabular_lineage_snapshots",
]
