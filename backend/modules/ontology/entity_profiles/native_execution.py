"""Planner tuning and optimistic concurrency for a bounded native profile page."""

from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.modules.ontology.entity_profiles.shared import EntityProfileMaterializationSummary


class ProfilePageConflict(RuntimeError):
    """A concurrent profile writer invalidated this page's staged state."""


def retry_profile_page(
    session: Session, consolidate: Callable[[], EntityProfileMaterializationSummary]
) -> EntityProfileMaterializationSummary:
    for _ in range(3):
        try:
            # Roll back every output and temporary snapshot before retrying.
            # The caller's earlier materialization work remains intact.
            with session.begin_nested():
                return consolidate()
        except ProfilePageConflict:
            continue
    raise ProfilePageConflict(
        "Entity profile consolidation conflicted with concurrent edits "
        "on all 3 attempts; this profile page was rolled back"
    )


def execute_profile_statement(session: Session, statement: Any, params: dict[str, Any]) -> Any:
    # The enclosing page savepoint restores these settings on failure.
    prior = session.execute(
        text(
            "SELECT current_setting('enable_nestloop') AS enable_nestloop, "
            "current_setting('work_mem') AS work_mem, "
            "current_setting('max_parallel_workers_per_gather') AS max_parallel_workers"
        )
    ).one()
    session.execute(
        text(
            "SELECT set_config('enable_nestloop', 'off', true), "
            "set_config('work_mem', '64MB', true), "
            "set_config('max_parallel_workers_per_gather', '0', true)"
        )
    )
    counts = session.execute(statement, params).one()
    session.execute(
        text(
            "SELECT set_config('enable_nestloop', :enable_nestloop, true), "
            "set_config('work_mem', :work_mem, true), "
            "set_config('max_parallel_workers_per_gather', :max_parallel_workers, true)"
        ),
        dict(prior._mapping),
    )
    # ON CONFLICT skips both unchanged rows and rows changed by another writer.
    # A fresh statement snapshot distinguishes them, including writers that
    # committed while the upsert waited. Written rows remain locked by us.
    same_branch = same_scope_sql(
        "current.project_branch_id",
        "selected.project_branch_id",
        left_table="entity_profiles",
        right_table="profile_entities",
    )
    conflict = session.execute(
        text(f"""
        SELECT EXISTS (
          SELECT 1 FROM profile_entities selected
          LEFT JOIN profile_existing expected ON expected.entity_id = selected.id
          LEFT JOIN entity_profiles current ON current.entity_id = selected.id
            AND current.tenant_id IS NOT DISTINCT FROM selected.tenant_id
            AND current.project_id = selected.project_id
            AND {same_branch}
          WHERE NOT (selected.id = ANY(CAST(:written_ids AS uuid[])))
            AND current.xmin::text IS DISTINCT FROM expected.row_version
        )
        """),
        {"written_ids": counts.written_ids or []},
    ).scalar_one()
    if conflict:
        raise ProfilePageConflict("Concurrent profile edit invalidated staged state")
    return counts
