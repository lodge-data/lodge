"""Redispatch extraction batches whose queue message or runner was lost."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.project_branches.runtime import active_project_branch_scopes
from backend.modules.ontology.extraction_batch.runner_db import (
    reclaimable_extraction_batch_ids,
    reserve_extraction_batch_recovery,
)
from backend.workers.ontology_extraction import enqueue_extraction_batch


def run_scheduled_ontology_extraction_recovery(session: Session) -> int:
    """Re-enqueue recoverable batches in Main and every active branch."""

    handled = 0
    for project_branch_id in list(active_project_branch_scopes(session)):
        with selected_branch_scope(project_branch_id):
            batch_ids = reclaimable_extraction_batch_ids(session)
            for batch_id in batch_ids:
                reservation_token = uuid.uuid4()
                if not reserve_extraction_batch_recovery(
                    session,
                    batch_id=batch_id,
                    reservation_token=reservation_token,
                ):
                    continue
                enqueue_extraction_batch(
                    batch_id=batch_id,
                    project_branch_id=project_branch_id,
                    recovery_dispatch_token=reservation_token,
                )
                handled += 1
    return handled


__all__ = ["run_scheduled_ontology_extraction_recovery"]
