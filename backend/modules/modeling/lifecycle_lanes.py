"""Claim lanes for the model run and deployment lifecycles.

A run's submission and Azure ML status checks, and a deployment's provisioning,
Azure status checks and stop, used to schedule themselves: each attempt
enqueued a delayed successor, and the recovery sweep re-dispatched any row
whose ``updated_at`` had been quiet for five minutes. A successor that arrived
late, or a deployment waiting for its Container App (which polled without
writing the row), picked up a second chain from the sweep, and chains never
merged.

Each lifecycle row now carries ``lifecycle_next_at`` and
``lifecycle_claim_token`` and follows ``backend.modules.modeling.claim_lane``:

- Every message carries the row's claim token, and the row's status when the
  token was written picks the actor. A delivery acts only while it holds that
  token, and every write it makes re-checks it, so duplicates and late
  messages do nothing.
- An attempt that leaves work to do hands the row to one delayed successor:
  the token is rotated in the attempt's own outcome transaction and the
  successor carries the new one, after the poll interval while Azure is still
  working, a jittered backoff after a failure, or at once when another actor
  must take over. Polling keeps the 10 to 20 second cadence.
- The recovery sweep only claims rows whose successor did not start within
  ``SUCCESSOR_GRACE_SECONDS`` (lost) or that nothing scheduled. Its claim
  rotates the token, so if the lost successor turns up it does nothing: a
  successor and a sweep dispatch can never both act.
- The API claims a row right after creating it, or after a cancel or stop
  request when no attempt is running, which strands any successor waiting in
  the queue.
- Failures are bounded, and Azure refusing the caller's identity (401/403)
  ends the lane at once with the error recorded on the row.

A row in a dispatched status with no schedule is due now, so a row that no
code scheduled is still picked up by the next sweep.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.modeling.lifecycle import ModelRun
from backend.models.modeling.serving import ModelDeployment
from backend.modules.modeling.claim_lane import ClaimLane, is_waiting, pass_on
from backend.modules.modeling.compute_admission import ACTIVE_RUN_STATUSES

#: How long a dispatched message holds its row before the sweep may dispatch it
#: again. It covers the wait in the modeling queue; a lost message is
#: re-dispatched once it lapses.
DISPATCH_LEASE_SECONDS = 900
#: How long past its delay a successor may wait in the queue before the sweep
#: treats it as lost and dispatches the row again.
SUCCESSOR_GRACE_SECONDS = DISPATCH_LEASE_SECONDS
#: How far past an actor's time limit a running attempt holds its row.
EXECUTION_LEASE_MARGIN_SECONDS = 300
#: Rows each lifecycle lane dispatches per sweep, across every branch.
LIFECYCLE_DISPATCH_LIMIT = 25

DEPLOYMENT_LIFECYCLE_STATUSES = frozenset({"queued", "provisioning", "stopping"})


def execution_lease_seconds(actor: Any) -> int:
    """How long one execution of a Dramatiq actor holds its row."""

    return int(actor.options["time_limit"]) // 1000 + EXECUTION_LEASE_MARGIN_SECONDS


def _set_token(row: Any, token: str | None) -> None:
    row.lifecycle_claim_token = token


RUN_LIFECYCLE_LANE = ClaimLane(
    label="model run lifecycle",
    model=ModelRun,
    next_at="lifecycle_next_at",
    status_attr="status",
    statuses=frozenset(ACTIVE_RUN_STATUSES),
    get_token=lambda run: run.lifecycle_claim_token,
    set_token=_set_token,
    null_is_due=True,
)

DEPLOYMENT_LIFECYCLE_LANE = ClaimLane(
    label="model deployment lifecycle",
    model=ModelDeployment,
    next_at="lifecycle_next_at",
    status_attr="status",
    statuses=DEPLOYMENT_LIFECYCLE_STATUSES,
    get_token=lambda deployment: deployment.lifecycle_claim_token,
    set_token=_set_token,
    null_is_due=True,
)


def schedule_successor(session: Session, lane: ClaimLane, row: Any, delay_seconds: float) -> None:
    """Hand the row to one successor message ``delay_seconds`` from now."""

    pass_on(session, lane, row, delay_seconds, grace_seconds=SUCCESSOR_GRACE_SECONDS)


def wake_if_idle(row: Any) -> None:
    """Make a lifecycle row with no running attempt due now (after a cancel or stop request).

    The API then claims it at once, which strands a successor still waiting in
    the queue. A running attempt keeps the row: it sees the request when it
    next reads the row, or hands the row to the actor the new status needs.
    """

    if is_waiting(row.lifecycle_claim_token):
        row.lifecycle_next_at = None


__all__ = [
    "DEPLOYMENT_LIFECYCLE_LANE",
    "DEPLOYMENT_LIFECYCLE_STATUSES",
    "DISPATCH_LEASE_SECONDS",
    "EXECUTION_LEASE_MARGIN_SECONDS",
    "LIFECYCLE_DISPATCH_LIMIT",
    "RUN_LIFECYCLE_LANE",
    "SUCCESSOR_GRACE_SECONDS",
    "execution_lease_seconds",
    "schedule_successor",
    "wake_if_idle",
]
