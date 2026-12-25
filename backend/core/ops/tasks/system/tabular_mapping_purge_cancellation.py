"""Close out mapping purges whose worker died after somebody cancelled them.

Mapping purges no longer have a recovery sweep of their own. The explicit
``ADOPTED_RUN_KINDS`` tuple gives them to the scheduler's run dispatch sweep, which fails,
flags, and reclaims them on the same implementation as every other adopter.

What the shared sweep cannot do is end a cancelled purge. Recovery refuses to
re-dispatch a run with a pending cancellation, which is right for a purge --
it deletes graph rows, and restarting a destructive run an operator asked to
stop is not a recovery. But that refusal is also why nothing ends it: the row
keeps its lease, keeps the mapping's single-flight slot and keeps blocking
branch merges until the 6h deadline finally force-fails it with the wrong
reason. This finalizes it as ``cancelled`` within a tick instead, bounded by
the same ``reclaim_grace`` the sweep uses so a worker that is merely slow is
never terminalized under its own committing deletes.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.runtime import recoverable_project_branch_scopes
from backend.modules.ontology.tabular_mapping.purge_runs import (
    finalize_stale_mapping_purge_cancellations,
)

logger = logging.getLogger(__name__)


def run_scheduled_mapping_purge_cancellation(session: Session) -> int:
    """Finalize cancelled purges nobody is running. Returns the count."""

    finalized = 0
    for scope in recoverable_project_branch_scopes(session):
        try:
            with selected_branch_scope(scope):
                closed = finalize_stale_mapping_purge_cancellations(session)
                session.commit()
        except Exception:
            # One scope must not cost every scope ordered after it. Both
            # ontology sweeps used to loop branches on a single session and
            # commit inside it, so recovery coverage depended on branch UUID
            # order.
            session.rollback()
            logger.exception(
                "mapping purge cancellation finalization failed in scope %s; other "
                "scopes still ran",
                scope,
            )
            continue
        if closed:
            finalized += closed
            logger.warning(
                "finalized %d cancelled mapping purge run(s) in scope %s whose worker "
                "never came back",
                closed,
                scope,
            )
    return finalized


__all__ = ["run_scheduled_mapping_purge_cancellation"]
