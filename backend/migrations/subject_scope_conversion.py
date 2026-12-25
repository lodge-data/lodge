"""Retire the legacy subject-scope tables (revision 0705).

Projects with an active subject-scope policy are refused (see
``access_conversion``). Rows that governed nothing are kept as private evidence.
"""

from __future__ import annotations

import time

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.migrations.access_conversion import refuse_legacy_policies, snapshot_rows

REVISION = "0705"
LOCK_ATTEMPTS = 480
LOCK_PAUSE_SECONDS = 0.25
LEGACY_TABLES = (
    "subject_scope_policies",
    "subject_identity_rules",
    "subject_assignments",
    "principal_subject_bindings",
    "subject_reconciliation_runs",
)


def legacy_tables_present(connection: Connection) -> bool:
    return all(
        connection.scalar(text("SELECT to_regclass(:t)"), {"t": f"public.{table}"})
        for table in LEGACY_TABLES
    )


def retire_legacy_tables(engine: Engine) -> None:
    with engine.connect() as connection:
        projects = list(
            connection.scalars(
                text(
                    "SELECT DISTINCT p.project_id FROM subject_scope_policies p "
                    "WHERE p.active AND (p.blocks_read OR p.blocks_write OR p.blocks_export "
                    "OR p.blocks_embed OR p.blocks_agent OR p.blocks_aggregate) "
                    "AND NOT EXISTS(SELECT 1 FROM lodge_private.legacy_access_conversions c "
                    "WHERE c.revision=:revision AND c.project_id=p.project_id) "
                    "ORDER BY p.project_id"
                ),
                {"revision": REVISION},
            )
        )
    refuse_legacy_policies(REVISION, "subject-scope policies", projects)
    # Rows no policy used (tenant bindings, identity rules, runs) are retained.
    with engine.begin() as connection, Session(bind=connection) as session:
        for table in LEGACY_TABLES:
            snapshot_rows(session, REVISION, table, "true", {})
        session.flush()
    # Existing entity edges must participate even in projects that had no
    # subject policy. Each project commits separately and retrying is harmless.
    with engine.connect() as connection:
        lineage_projects = list(
            connection.scalars(
                text(
                    "SELECT DISTINCT d.project_id FROM asset_edges e "
                    "JOIN entities d ON d.id=e.downstream_id "
                    "WHERE e.upstream_kind='entity' AND e.downstream_kind='entity' "
                    "ORDER BY d.project_id"
                )
            )
        )
    for project_id in lineage_projects:
        for attempt in range(1, LOCK_ATTEMPTS + 1):
            try:
                with engine.begin() as connection:
                    connection.execute(
                        text(
                            "SELECT lodge_private.refresh_entity_lineage_scope(:p, "
                            "ARRAY(SELECT coalesce(i.logical_asset_id,e.id) FROM entities e "
                            "LEFT JOIN lodge_private.asset_access_instances i "
                            "ON i.project_id=e.project_id "
                            "AND i.asset_kind='entity' AND i.asset_id=e.id WHERE e.project_id=:p))"
                        ),
                        {"p": project_id},
                    )
                break
            except DBAPIError as exc:
                if getattr(exc.orig, "pgcode", None) != "55P03" or attempt == LOCK_ATTEMPTS:
                    raise
                time.sleep(LOCK_PAUSE_SECONDS)
