"""Branch-routed worker for complete map space-time searches."""

from __future__ import annotations

import logging
import uuid

import dramatiq

import backend.workers.runtime as _runtime

logger = logging.getLogger(__name__)


@dramatiq.actor(queue_name="background", max_retries=0, time_limit=3_600_000)
def run_geo_space_time_search(run_id: str, project_branch_id: str | None = None) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument

    try:
        parsed_run_id = uuid.UUID(run_id)
        parsed_branch_id = resolve_project_branch_argument(project_branch_id)
    except (TypeError, ValueError):
        logger.warning("Space-time search rejected: invalid run or branch id")
        return
    with selected_branch_scope(parsed_branch_id):
        with _runtime.get_session() as session:
            from backend.modules.ontology.geo.space_time_search import execute_space_time_search

            execute_space_time_search(session, run_id=parsed_run_id)
            session.commit()


__all__ = ["run_geo_space_time_search"]
