"""Lease-aware claiming and scoped writes for project branch runs."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.runtime import Claimed, adopt_run, claim_run, fenced_update
from backend.core.runtime.contract import run_column
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranchMergeRun
from backend.modules.project_branches.run_kind import BRANCH_RUN_KIND


def claim_branch_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    adopted_lease_token: uuid.UUID | None = None,
) -> ProjectBranchMergeRun | None:
    """Take ownership of a branch run, or return None if it is not ours."""

    run = session.get(ProjectBranchMergeRun, run_id)
    if run is None:
        return None
    with branch_run_write_scope(run):
        if adopted_lease_token is not None:
            claim = adopt_run(session, BRANCH_RUN_KIND, run_id, adopted_lease_token)
        else:
            claim = claim_run(session, BRANCH_RUN_KIND, run_id)
        if not isinstance(claim, Claimed):
            return None
        fenced_update(
            session,
            BRANCH_RUN_KIND,
            run_id,
            claim.lease_token,
            {
                "stage": "checks",
                "started_at": func.coalesce(run_column(BRANCH_RUN_KIND, "started_at"), utcnow()),
            },
        )
        session.commit()
    session.refresh(run)
    return run


def branch_run_write_scope(run: ProjectBranchMergeRun) -> Any:
    """Enter a run's branch so guarded control-table writes can match it."""

    return project_branch_scope(run.branch_id)


__all__ = ["branch_run_write_scope", "claim_branch_run"]
