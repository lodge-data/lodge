"""Worker that recomputes stale read-cache entries of one project after its data changed."""

from __future__ import annotations

import logging
from typing import Any

import dramatiq

import backend.workers.runtime as _runtime

logger = logging.getLogger(__name__)

#: A run is short by construction (a few entries, each bounded by the read itself).
TIME_LIMIT_MS = 10 * 60 * 1000


def lease_scope(project_id: str, branch_id: str | None) -> str:
    return f"refresh:{project_id}:{branch_id or 'main'}"


@dramatiq.actor(queue_name="maintenance", max_retries=0, time_limit=TIME_LIMIT_MS)
def refresh_read_cache_project(
    project_id: str, project_branch_id: str | None, specs: list[dict[str, Any]]
) -> None:
    """Recompute the project's stale entries, then release the scheduler's lease.

    Runs on the low-priority queue, never on a request path. The branch scope is
    the one the entries were read in, restored by the broker from the message.
    """

    import uuid

    from backend.api.ontology.read_cache_refresh import refresh_project
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import (
        project_branch_is_active,
        resolve_project_branch_argument,
    )
    from backend.modules.ontology.read_cache import store
    from backend.modules.ontology.read_cache.recorder import SYSTEM_ACTOR
    from backend.modules.ontology.read_model_entities import project_tenant_id

    try:
        branch_id = resolve_project_branch_argument(project_branch_id)
        with selected_branch_scope(branch_id):
            with _runtime.get_session() as session:
                if branch_id is not None and not project_branch_is_active(session, branch_id):
                    # Merged, discarded or archived since the entries were stored: nothing
                    # can read them again.
                    for spec in specs:
                        store.forget(spec["identity"])
                    return
                project_uuid = uuid.UUID(project_id)
                tenant_id = project_tenant_id(session, project_uuid)
            # Close the system session before assuming the no-grants principal.
            # Replays and their audit writes must use the governed runtime pool;
            # a retained system connection cannot be checked out in this scope.
            with (
                tenant_scope(tenant_id),
                principal_scope(
                    AccessPrincipal("guest", SYSTEM_ACTOR, viewer_project_id=project_uuid)
                ),
            ):
                with _runtime.get_session() as session:
                    outcomes = refresh_project(session, project_uuid, specs)
        logger.info("Read cache refresh project=%s outcomes=%s", project_id, outcomes)
    finally:
        store.release_lease(lease_scope(project_id, project_branch_id))


__all__ = ["lease_scope", "refresh_read_cache_project"]
