"""Fold the per-refresh blocked runs written before standing blocks existed.

`record_blocked_ontology_projection_for_asset` now keeps one run per standing
block. Earlier, every refresh of an unconfigured source wrote its own blocked
run, so a frequently synced table accumulated thousands. A streak is a source's
consecutive blocked contract runs with the same write scope and blockers and no
other run between them. Each streak folds into its first run, shaped like a
live standing block: started_at is when the block began, and the metadata
records how many refreshes it covered and the latest one. The rest are deleted.
Blocked runs write no ontology output, so nothing references their results. A
run with any other outcome between two blocks keeps them apart.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.asset_contracts.blocked import (
    BLOCKED_PROJECTOR_ID,
    LAST_BLOCKED_AT_KEY,
    REPEAT_COUNT_KEY,
)


@dataclass(frozen=True)
class BlockedSource:
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID
    project_branch_id: uuid.UUID | None
    source_asset_kind: str
    source_asset_id: uuid.UUID


@dataclass(frozen=True)
class SourceCompaction:
    streaks_folded: int
    runs_deleted: int


def _source_predicate(source: BlockedSource) -> str:
    """Equality, not IS NOT DISTINCT FROM, so each source seeks its index."""

    nullable = " AND ".join(
        f"{column} IS NULL" if getattr(source, column) is None else f"{column} = :{column}"
        for column in ("tenant_id", "project_branch_id")
    )
    return (
        f"{nullable} AND project_id = :project_id"
        " AND source_asset_kind = :source_asset_kind AND source_asset_id = :source_asset_id"
    )


# Gaps and islands: within one source, runs of the same block key that are
# adjacent in time share an island number. Non-block runs have a NULL key, so
# they only ever split islands.
_STREAKS_SQL = """
    WITH keyed AS (
        SELECT id, started_at,
               CASE WHEN status = 'blocked' AND projector_id = :projector
                    THEN write_scope || '|'
                         || coalesce(metadata_json->'contract_blockers', 'null')::text
               END AS block_key,
               coalesce((metadata_json->>:count_key)::int, 1) AS refreshes,
               coalesce((metadata_json->>:last_key)::timestamptz, started_at) AS last_blocked_at
        FROM ontology_projection_runs
        WHERE {predicate}
    ), islands AS (
        SELECT *, row_number() OVER (ORDER BY started_at, id)
                  - row_number() OVER (PARTITION BY block_key ORDER BY started_at, id) AS island
        FROM keyed
    )
    SELECT id,
           row_number() OVER (PARTITION BY block_key, island ORDER BY started_at, id)
               AS from_first,
           count(*) OVER (PARTITION BY block_key, island) AS members,
           sum(refreshes) OVER (PARTITION BY block_key, island) AS refreshes,
           max(last_blocked_at) OVER (PARTITION BY block_key, island) AS last_blocked_at
    FROM islands
    WHERE block_key IS NOT NULL
"""


def blocked_sources(session: Session) -> list[BlockedSource]:
    """Every source with more than one blocked contract run."""

    rows = session.execute(
        text(
            """
            SELECT tenant_id, project_id, project_branch_id, source_asset_kind, source_asset_id
            FROM ontology_projection_runs
            WHERE status = 'blocked' AND projector_id = :projector
            GROUP BY 1, 2, 3, 4, 5
            HAVING count(*) > 1
            ORDER BY 2, 5
            """
        ),
        {"projector": BLOCKED_PROJECTOR_ID},
    ).all()
    return [BlockedSource(*row) for row in rows]


def compact_source(session: Session, source: BlockedSource) -> SourceCompaction:
    """Fold one source's blocked streaks. The caller commits; rerunning is a no-op."""

    streaks = (
        session.execute(
            text(_STREAKS_SQL.format(predicate=_source_predicate(source))),
            {
                **asdict(source),
                "projector": BLOCKED_PROJECTOR_ID,
                "count_key": REPEAT_COUNT_KEY,
                "last_key": LAST_BLOCKED_AT_KEY,
            },
        )
        .mappings()
        .all()
    )
    kept = [row for row in streaks if row["from_first"] == 1 and row["members"] > 1]
    doomed = [row["id"] for row in streaks if row["from_first"] > 1]
    for row in kept:
        session.execute(
            text(
                "UPDATE ontology_projection_runs SET metadata_json = metadata_json "
                "|| jsonb_build_object(:count_key, CAST(:refreshes AS int), "
                ":last_key, CAST(:last_blocked_at AS text)) WHERE id = :id"
            ),
            {
                "count_key": REPEAT_COUNT_KEY,
                "last_key": LAST_BLOCKED_AT_KEY,
                "refreshes": int(row["refreshes"]),
                "last_blocked_at": row["last_blocked_at"].isoformat(),
                "id": row["id"],
            },
        )
    if doomed:
        session.execute(
            text("DELETE FROM ontology_projection_runs WHERE id = ANY(:ids)"), {"ids": doomed}
        )
    return SourceCompaction(streaks_folded=len(kept), runs_deleted=len(doomed))


__all__ = ["BlockedSource", "SourceCompaction", "blocked_sources", "compact_source"]
