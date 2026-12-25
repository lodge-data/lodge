"""Shared planner-statistics refresh helpers for identity resolution."""

from __future__ import annotations

import os
import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table

IDENTITY_RESOLUTION_STATISTICS_REFRESHED_PROJECTS_KEY = (
    "ontology_identity_resolution_statistics_refreshed_projects"
)
HARD_IDENTIFIER_STATISTICS_REFRESHED_PROJECTS_KEY = (
    "ontology_hard_identifier_statistics_refreshed_projects"
)

IDENTITY_RESOLUTION_STATISTICS_TABLES = (
    "entities",
    "entity_identifier_claims",
    "entity_tabular_contributions",
)
HARD_IDENTIFIER_STATISTICS_TABLES = (
    "entities",
    "entity_identifier_claims",
)

MIN_PROJECT_ENTITIES_FOR_STATISTICS_REFRESH = 50_000
MAX_MODIFIED_FRACTION_WITHOUT_REFRESH = 0.01
MIN_MODIFIED_ROWS_FOR_REFRESH = 1_000


def refresh_identity_resolution_statistics(
    session: Session,
    *,
    project_id: uuid.UUID,
    min_project_entities: int = MIN_PROJECT_ENTITIES_FOR_STATISTICS_REFRESH,
) -> None:
    """Refresh planner stats once per project when the project is large enough.

    PostgreSQL ANALYZE is table-wide, not project-scoped. On shared dev and
    enterprise databases, running it for every tiny resolution run makes a small
    project pay for unrelated million-row ontology tables. The capped project
    entity scan keeps small and mid-sized runs cheap while preserving explicit
    ANALYZE for genuinely large resolution workloads where stale planner stats
    can dominate runtime.
    """

    if os.environ.get("LODGE_SKIP_IDENTITY_RESOLUTION_ANALYZE") == "1":
        return
    refreshed_projects = session.info.setdefault(
        IDENTITY_RESOLUTION_STATISTICS_REFRESHED_PROJECTS_KEY,
        set(),
    )
    if project_id in refreshed_projects:
        return
    if not project_entity_count_meets_threshold(
        session,
        project_id=project_id,
        min_project_entities=min_project_entities,
    ):
        refreshed_projects.add(project_id)
        return
    if min_project_entities > 0 and identity_resolution_statistics_are_fresh(session):
        refreshed_projects.add(project_id)
        return
    for table_name in IDENTITY_RESOLUTION_STATISTICS_TABLES:
        analyze_table(session, table_name)
    refreshed_projects.add(project_id)


def refresh_identifier_claim_statistics(session: Session, *, inserted_claims: int) -> None:
    """ANALYZE the claims table after a cold backfill inserted many rows.

    The preflight statistics refresh runs before the claim backfill, so a
    first run on a large project plans every later claim lookup on the
    pre-backfill statistics. On a large project that put the
    evidence-freshness count on the (project, revoked) index and walked every
    claim in the project once per accepted decision. Small backfills stay on autovacuum's schedule.
    """

    if os.environ.get("LODGE_SKIP_IDENTITY_RESOLUTION_ANALYZE") == "1":
        return
    if inserted_claims < MIN_MODIFIED_ROWS_FOR_REFRESH:
        return
    analyze_table(session, "entity_identifier_claims")


def identity_resolution_statistics_are_fresh(session: Session) -> bool:
    """Return whether PostgreSQL already has recent low-churn table statistics."""

    rows = session.execute(
        text(
            """
            SELECT
              relname,
              n_live_tup,
              n_mod_since_analyze,
              GREATEST(last_analyze, last_autoanalyze) AS analyzed_at
            FROM pg_stat_user_tables
            WHERE schemaname = current_schema()
              AND relname = ANY(:table_names)
            """
        ),
        {"table_names": list(IDENTITY_RESOLUTION_STATISTICS_TABLES)},
    ).all()
    if len(rows) != len(IDENTITY_RESOLUTION_STATISTICS_TABLES):
        return False
    for row in rows:
        analyzed_at = row.analyzed_at
        if analyzed_at is None:
            return False
        refresh_threshold = max(
            MIN_MODIFIED_ROWS_FOR_REFRESH,
            int(row.n_live_tup or 0) * MAX_MODIFIED_FRACTION_WITHOUT_REFRESH,
        )
        if int(row.n_mod_since_analyze or 0) > refresh_threshold:
            return False
    return True


def project_entity_count_meets_threshold(
    session: Session,
    *,
    project_id: uuid.UUID,
    min_project_entities: int = MIN_PROJECT_ENTITIES_FOR_STATISTICS_REFRESH,
) -> bool:
    if min_project_entities <= 0:
        return True
    row = session.execute(
        text(
            """
            SELECT count(*)::bigint AS sampled_entities
            FROM (
                SELECT 1
                FROM entities
                WHERE project_id = :project_id
                LIMIT :entity_limit
            ) project_entities
            """
        ),
        {
            "project_id": project_id,
            "entity_limit": int(min_project_entities),
        },
    ).one()
    return int(row.sampled_entities or 0) >= int(min_project_entities)


__all__ = [
    "HARD_IDENTIFIER_STATISTICS_REFRESHED_PROJECTS_KEY",
    "HARD_IDENTIFIER_STATISTICS_TABLES",
    "IDENTITY_RESOLUTION_STATISTICS_REFRESHED_PROJECTS_KEY",
    "IDENTITY_RESOLUTION_STATISTICS_TABLES",
    "MAX_MODIFIED_FRACTION_WITHOUT_REFRESH",
    "MIN_PROJECT_ENTITIES_FOR_STATISTICS_REFRESH",
    "MIN_MODIFIED_ROWS_FOR_REFRESH",
    "identity_resolution_statistics_are_fresh",
    "project_entity_count_meets_threshold",
    "refresh_identity_resolution_statistics",
]
