"""Worker that stores a branch's merge readiness after each commit.

The work is a readiness check (``readiness_refresh``): O(the commit's delta +
what changed since the stored verdict) once a branch has one, and the full
check once for a branch that has none. It holds no run row: a lost message or
a failed check only means the merge checks more itself, as it did before.
"""

from __future__ import annotations

import logging
import uuid

import dramatiq

logger = logging.getLogger(__name__)

#: A first full check of a multi-million-entry branch can take many minutes.
READINESS_TIME_LIMIT_MS = 3 * 60 * 60 * 1000


# Beside the branch runs (VM_BRANCH_WORKER_QUEUES): a merge right after a
# commit re-checks only what the stored readiness has not covered yet.
@dramatiq.actor(queue_name="branch_runs", max_retries=0, time_limit=READINESS_TIME_LIMIT_MS)
def refresh_branch_readiness_actor(branch_id: str) -> None:
    """Refresh one branch's stored readiness, reading from Main like a merge does."""

    try:
        parsed = uuid.UUID(branch_id)
    except ValueError:
        logger.warning("Invalid branch_id=%r for a readiness refresh", branch_id)
        return

    import backend.workers.runtime as runtime
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch
    from backend.modules.project_branches.readiness_refresh import refresh_branch_readiness

    runtime.refresh_settings_overrides()
    # Main, explicitly: the checks enter the branch scope themselves, and the
    # broker middleware would otherwise pin the enqueueing context's branch.
    with selected_branch_scope(None), runtime.get_session() as session:
        branch = session.get(ProjectBranch, parsed)
        if branch is None:
            return
        tenant_id = branch.tenant_id
        session.rollback()
        with tenant_scope(tenant_id):
            report = refresh_branch_readiness(session, parsed)
    if report is not None:
        logger.info(
            "branch %s readiness refreshed: ready=%s mode=%s",
            parsed,
            report.get("ready"),
            (report.get("readiness") or {}).get("mode"),
        )
