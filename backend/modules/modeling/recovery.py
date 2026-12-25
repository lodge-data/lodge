"""Scheduler dispatch for model run, deployment, billing and inference recovery.

Both cost lanes are dispatched only by this sweep; the run and deployment
lifecycle lanes are carried by their own successor messages, and this sweep
recovers rows whose successor was lost or that nothing scheduled (see
``backend.modules.modeling.claim_lane``). Each tick, every lane
finds the branches that hold due rows, whatever the branch's state (a deleted
branch's running job still needs its status checked and its cost reconciled),
and claims due rows inside each of those branches, because the branch write
guard refuses to claim a row from outside its branch. A lane dispatches at most
its per-tick limit across all branches.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, literal
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.modeling.claim_lane import Claim, ClaimLane, claim_due
from backend.modules.modeling.cost_reconciliation import CLAIM_SECONDS
from backend.modules.modeling.lifecycle_lanes import (
    DEPLOYMENT_LIFECYCLE_LANE,
    DISPATCH_LEASE_SECONDS,
    LIFECYCLE_DISPATCH_LIMIT,
    RUN_LIFECYCLE_LANE,
)
from backend.workers.model_deployment_costs import (
    DEPLOYMENT_COST_TARGET,
    enqueue_model_deployment_cost_reconciliation,
)
from backend.workers.model_deployments import send_model_deployment_message
from backend.workers.model_inference_recovery import (
    enqueue_abandoned_inference_failure,
    enqueue_admitted_inference_recovery,
)
from backend.workers.model_run_costs import (
    RUN_COST_TARGET,
    enqueue_model_run_cost_reconciliation,
)
from backend.workers.modeling import send_model_run_message

RECOVERY_LIMIT = 25
INFERENCE_RECOVERY_QUIET_SECONDS = 600
#: Cost queries dispatched per row kind per sweep. The sweep is the only
#: dispatcher of cost work (workers never enqueue a successor), so this bounds
#: the Azure Cost Management request rate the fleet can generate.
COST_DISPATCH_LIMIT = 25


def _due_branches(session: Session, lane: ClaimLane, now: datetime) -> list[uuid.UUID | None]:
    """Branch ids of the lane's due rows (None for Main), most overdue first.

    Reads only ``project_branch_id`` across every branch; each claim then runs
    inside its own branch.
    """

    model = lane.model
    branch = col(model.project_branch_id)
    oldest = func.min(func.coalesce(col(getattr(model, lane.next_at)), literal(now)))
    return list(
        session.exec(
            select(branch)
            .where(lane.dispatched(), lane.due(now))
            .group_by(branch)
            .order_by(oldest.asc())
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def _dispatch_lane(
    session: Session,
    lane: ClaimLane,
    *,
    now: datetime,
    limit: int,
    lease_seconds: int,
    send: Callable[[Claim], None],
) -> int:
    dispatched = 0
    for branch_id in _due_branches(session, lane, now):
        if dispatched >= limit:
            break
        with selected_branch_scope(branch_id):
            claims = claim_due(
                session, lane, now=now, limit=limit - dispatched, lease_seconds=lease_seconds
            )
        for claim in claims:
            send(claim)
        dispatched += len(claims)
    return dispatched


def recover_model_runs(session: Session) -> int:
    """Dispatch due run submissions, status checks and cost queries."""

    now = datetime.now(timezone.utc)
    return _dispatch_lane(
        session,
        RUN_LIFECYCLE_LANE,
        now=now,
        limit=LIFECYCLE_DISPATCH_LIMIT,
        lease_seconds=DISPATCH_LEASE_SECONDS,
        send=lambda claim: send_model_run_message(claim.row_id, claim.status, claim.token),
    ) + _dispatch_lane(
        session,
        RUN_COST_TARGET.lane,
        now=now,
        limit=COST_DISPATCH_LIMIT,
        lease_seconds=CLAIM_SECONDS,
        send=lambda claim: enqueue_model_run_cost_reconciliation(claim.row_id, claim.token),
    )


def _recover_inference_requests(session: Session, now: datetime) -> int:
    """Redispatch inference requests whose worker went quiet, without duplicate inference."""

    inference_quiet_before = now - timedelta(seconds=INFERENCE_RECOVERY_QUIET_SECONDS)
    requests = session.exec(
        select(ModelInferenceRequest)
        .where(
            ModelInferenceRequest.updated_at <= inference_quiet_before,
            col(ModelInferenceRequest.status).in_(["admitted", "running"]),
        )
        .order_by(col(ModelInferenceRequest.updated_at).asc())
        .limit(RECOVERY_LIMIT)
        .with_for_update(skip_locked=True)
    ).all()
    for row in requests:
        row.updated_at = now
        session.add(row)
    session.commit()
    for request in requests:
        if request.status == "admitted":
            enqueue_admitted_inference_recovery(request.id)
        else:
            enqueue_abandoned_inference_failure(request.id)
    return len(requests)


def recover_model_serving(session: Session) -> int:
    """Dispatch due deployment lifecycle work and cost queries, then stale inference."""

    now = datetime.now(timezone.utc)
    lifecycle = _dispatch_lane(
        session,
        DEPLOYMENT_LIFECYCLE_LANE,
        now=now,
        limit=LIFECYCLE_DISPATCH_LIMIT,
        lease_seconds=DISPATCH_LEASE_SECONDS,
        send=lambda claim: send_model_deployment_message(claim.row_id, claim.status, claim.token),
    )
    costs = _dispatch_lane(
        session,
        DEPLOYMENT_COST_TARGET.lane,
        now=now,
        limit=COST_DISPATCH_LIMIT,
        lease_seconds=CLAIM_SECONDS,
        send=lambda claim: enqueue_model_deployment_cost_reconciliation(claim.row_id, claim.token),
    )
    return lifecycle + costs + _recover_inference_requests(session, now)
