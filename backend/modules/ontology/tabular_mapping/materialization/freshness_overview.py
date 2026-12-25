"""Report materialization freshness for a project."""

from typing import Any

from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping.materialization.freshness_snapshots import (
    CURRENT_STATUSES,
    _active_mapping_snapshots,
    _freshness_status,
    _snapshot_detail,
)


def _project_active_mapping_materialization_freshness_in_scope(
    session: Session,
    *,
    project: Project,
    max_details: int = 100,
) -> dict[str, Any]:
    rows = _active_mapping_snapshots(session, project=project)
    status_counts: dict[str, int] = {
        "fresh": 0,
        "stale": 0,
        "never_run": 0,
        "not_terminal": 0,
        "row_errors": 0,
        "live": 0,
    }
    details: list[dict[str, Any]] = []
    for snapshot in rows:
        status = _freshness_status(snapshot)
        status_counts[status] = status_counts.get(status, 0) + 1
        if status not in CURRENT_STATUSES and len(details) < max_details:
            details.append(_snapshot_detail(snapshot, status=status))

    stale = status_counts.get("stale", 0)
    problem_count = len(rows) - sum(status_counts.get(status, 0) for status in CURRENT_STATUSES)
    return {
        "active_mappings_scanned": len(rows),
        "fresh_mappings": status_counts.get("fresh", 0),
        "live_mappings": status_counts.get("live", 0),
        "stale_mappings": stale,
        "never_run_mappings": status_counts.get("never_run", 0),
        "not_terminal_mappings": status_counts.get("not_terminal", 0),
        "row_error_mappings": status_counts.get("row_errors", 0),
        "cache_incomplete_mappings": status_counts.get("cache_incomplete", 0),
        "paused_mappings": sum(1 for row in rows if row.get("automatic_refresh_paused")),
        "detail_limit": max_details,
        "details_truncated": max(problem_count - len(details), 0),
        "details": details,
    }


def project_active_mapping_materialization_freshness(
    session: Session,
    *,
    project: Project,
    max_details: int = 100,
) -> dict[str, Any]:
    """Scoped to the tenant it works for and restored on exit: the scheduled
    sweep walks every tenant's projects in one process, and a stamp that
    stays behind would misfile the next tenant's work."""
    with tenant_scope(project.tenant_id):
        return _project_active_mapping_materialization_freshness_in_scope(
            session, project=project, max_details=max_details
        )
