"""Durable schedule for delayed Azure cost reconciliation of model runs and deployments.

Azure bills a model run or deployment hours to days after it stops, so cost
reconciliation polls Cost Management until the tagged charge appears. The old
shape multiplied work: every failed delivery enqueued a delayed successor and
every five-minute recovery sweep started another chain for each ``pending`` or
``error`` row, so a few runs that Azure throttled or denied could pile up
thousands of live messages and failed attempts.

The schedule now lives on the row, and only the recovery sweep dispatches:

- ``cost_next_attempt_at`` (indexed where ``pending``) says when the next query
  may run. Completion or stop sets it to the anchor plus the initial delay.
- The sweep claims due rows under ``FOR UPDATE SKIP LOCKED``: it records a
  fresh ``claim_token``, pushes ``cost_next_attempt_at`` past the claim window
  and enqueues one message carrying the token. Nothing else enqueues a cost
  message, and a worker never schedules its own successor.
- A delivery starts only when its token matches the row's. Starting swaps in a
  token private to this execution, so a duplicate of the same message finds a
  stale token and returns without querying. The outcome is written only while
  the row still holds the execution token: an attempt that outlived its claim
  (the sweep re-dispatched it) cannot overwrite a newer one.
- A failed query backs off exponentially with jitter, never sooner than the
  upstream ``Retry-After``. A permanent rejection (authorization, a malformed
  request, unattributable data) or ``model_azure_cost_max_failures``
  consecutive failures end it as ``error`` with the reason on the row. Azure
  answering without a charge polls again until the billing window
  (``model_azure_cost_max_wait_seconds``) closes as ``unattributed``.

``error`` is terminal and never dispatched. ``pending`` with a due
``cost_next_attempt_at`` is the only state that queries Azure. The claim,
token and backoff primitives are shared with the run and deployment lifecycle
lanes in ``backend.modules.modeling.claim_lane``.
"""

from __future__ import annotations

import logging
import random
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cached_property
from typing import Any

from sqlmodel import Session

from backend.config import settings
from backend.modules.modeling import claim_lane
from backend.modules.modeling.azure_cost import AzureCostDataError
from backend.modules.modeling.azure_ml import AzureMLRequestError

logger = logging.getLogger(__name__)

STATE_KEY = "cost_reconciliation"
PENDING = "pending"
ERROR = "error"
#: How long a dispatched or running attempt holds the row before the sweep may
#: dispatch it again. Longer than the longest cost actor time limit (30
#: minutes) plus queue wait, so a live attempt is not doubled; a lost message
#: or crashed worker is re-dispatched once it lapses.
CLAIM_SECONDS = 3_600
#: Client errors a retry can fix: timeout, conflict, too early, throttled.
_RETRYABLE_CLIENT_STATUSES = frozenset({408, 409, 425, 429})


@dataclass(frozen=True)
class CostRetryPolicy:
    initial_delay_seconds: int
    poll_seconds: int
    error_retry_seconds: int
    max_failures: int
    max_wait_seconds: int

    @classmethod
    def from_settings(cls, settings: Any) -> CostRetryPolicy:
        return cls(
            initial_delay_seconds=settings.model_azure_cost_initial_delay_seconds,
            poll_seconds=settings.model_azure_cost_retry_seconds,
            error_retry_seconds=settings.model_azure_cost_error_retry_seconds,
            max_failures=settings.model_azure_cost_max_failures,
            max_wait_seconds=settings.model_azure_cost_max_wait_seconds,
        )


@dataclass(frozen=True)
class AttemptOutcome:
    """What one finished query decided: the row's next status, state and schedule."""

    status: str
    state: dict[str, Any]
    #: When the next query may run, or None when reconciliation ended.
    next_attempt_at: datetime | None


def first_attempt_at(anchor: datetime) -> datetime:
    """When a row that just completed or stopped should first query Azure."""

    return anchor + timedelta(seconds=settings.model_azure_cost_initial_delay_seconds)


def is_permanent(exc: BaseException) -> bool:
    """True when repeating the same query cannot succeed."""

    if isinstance(exc, AzureCostDataError):
        return True
    if isinstance(exc, AzureMLRequestError):
        return 400 <= exc.status_code < 500 and exc.status_code not in _RETRYABLE_CLIENT_STATUSES
    return False


def backoff_seconds(
    failures: int,
    retry_after: float | None,
    policy: CostRetryPolicy,
    rng: Callable[[], float] = random.random,
) -> int:
    """Exponential delay with equal jitter, never shorter than ``Retry-After``.

    Jitter spreads rows that failed together (one throttling burst) so they do
    not retry as a herd and get throttled again.
    """

    return claim_lane.backoff_seconds(
        failures,
        retry_after,
        base_seconds=policy.error_retry_seconds,
        cap_seconds=policy.poll_seconds,
        rng=rng,
    )


def _cleared(state: dict[str, Any]) -> dict[str, Any]:
    return {**state, "consecutive_failures": 0, "error": None, "error_status_code": None}


def after_failure(
    state: dict[str, Any],
    exc: BaseException,
    *,
    now: datetime,
    policy: CostRetryPolicy,
    rng: Callable[[], float] = random.random,
) -> AttemptOutcome:
    failures = int(state.get("consecutive_failures") or 0) + 1
    recorded = {
        **state,
        "consecutive_failures": failures,
        "error": str(exc),
        "error_status_code": getattr(exc, "status_code", None),
    }
    reason = None
    if is_permanent(exc):
        reason = "permanent_rejection"
    elif failures >= policy.max_failures:
        reason = "retries_exhausted"
    if reason is not None:
        return AttemptOutcome(
            status=ERROR, state={**recorded, "terminal_reason": reason}, next_attempt_at=None
        )
    delay = backoff_seconds(failures, getattr(exc, "retry_after_seconds", None), policy, rng)
    return AttemptOutcome(
        status=PENDING, state=recorded, next_attempt_at=now + timedelta(seconds=delay)
    )


def after_no_data(
    state: dict[str, Any], *, anchor: datetime, now: datetime, policy: CostRetryPolicy
) -> AttemptOutcome:
    """Azure answered without a tagged charge: poll again, or stop attributing."""

    if (now - anchor).total_seconds() >= policy.max_wait_seconds:
        return AttemptOutcome(status="unattributed", state=_cleared(state), next_attempt_at=None)
    return AttemptOutcome(
        status=PENDING,
        state=_cleared(state),
        next_attempt_at=now + timedelta(seconds=policy.poll_seconds),
    )


def after_billed(state: dict[str, Any]) -> AttemptOutcome:
    return AttemptOutcome(status="reconciled", state=_cleared(state), next_attempt_at=None)


@dataclass(frozen=True)
class CostTarget:
    """How one row kind (run or deployment) plugs into the schedule.

    The model must carry ``cost_reconciliation_status`` and
    ``cost_next_attempt_at``.
    """

    label: str
    model: type[Any]
    #: When billing could start to appear (completion or stop); None while live.
    anchor: Callable[[Any], datetime | None]
    get_state: Callable[[Any], dict[str, Any]]
    set_state: Callable[[Any, dict[str, Any]], None]
    #: Query Azure for the row's billed cost (micro-USD) from a claimed snapshot.
    query: Callable[[Any, datetime], int | None]
    #: Write a billed cost and its telemetry onto the row.
    apply_billed: Callable[[Session, Any, int, datetime], None]
    #: Extra writes for a failed query (telemetry).
    record_failure: Callable[[Session, Any, BaseException], None]

    @cached_property
    def lane(self) -> claim_lane.ClaimLane:
        """The claim lane over ``cost_next_attempt_at``; the token lives in the state."""

        def set_token(row: Any, token: str | None) -> None:
            state = dict(self.get_state(row))
            state.pop("claim_token", None)
            self.set_state(row, state if token is None else {**state, "claim_token": token})

        return claim_lane.ClaimLane(
            label=f"{self.label} cost reconciliation",
            model=self.model,
            next_at="cost_next_attempt_at",
            status_attr="cost_reconciliation_status",
            statuses=frozenset({PENDING}),
            get_token=lambda row: self.get_state(row).get("claim_token"),
            set_token=set_token,
        )


@dataclass(frozen=True)
class StartedAttempt:
    anchor: datetime
    snapshot: Any
    execution_token: str


def start_attempt(
    session: Session,
    target: CostTarget,
    row_id: uuid.UUID,
    claim_token: str | None,
    *,
    now: datetime,
) -> StartedAttempt | None:
    """Take ownership of a dispatched claim, or None when this delivery must not query.

    Swaps the dispatch token for one private to this execution and commits, so
    a duplicate of the same message blocks on the row lock and then finds a
    token it does not hold.
    """

    begun = claim_lane.begin(
        session, target.lane, row_id, claim_token, now=now, lease_seconds=CLAIM_SECONDS
    )
    if begun is None:
        return None
    row, execution_token = begun
    anchor = target.anchor(row)
    if anchor is None:
        session.rollback()
        return None
    state = target.get_state(row)
    target.set_state(
        row,
        {
            **state,
            "attempts": int(state.get("attempts") or 0) + 1,
            "attempted_at": now.isoformat(),
        },
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return StartedAttempt(anchor=anchor, snapshot=row, execution_token=execution_token)


def reconcile_once(
    target: CostTarget,
    row_id: uuid.UUID,
    claim_token: str | None,
    *,
    session_factory: Callable[[], AbstractContextManager[Session]],
    policy: CostRetryPolicy,
    now: Callable[[], datetime],
    rng: Callable[[], float] = random.random,
) -> AttemptOutcome | None:
    """Run one claimed query and record its outcome.

    None means this delivery did not own the row (a duplicate, a legacy
    message without a token, a terminal row) or lost its claim mid-query.
    """

    started_at = now()
    with session_factory() as session:
        started = start_attempt(session, target, row_id, claim_token, now=started_at)
    if started is None:
        return None
    failure: BaseException | None = None
    billed: int | None = None
    try:
        billed = target.query(started.snapshot, started_at)
    except Exception as exc:  # noqa: BLE001 - every failure is classified and recorded
        logger.warning(
            "Azure cost query failed for %s %s: %s", target.label, row_id, exc, exc_info=True
        )
        failure = exc
    finished = now()
    with session_factory() as session:
        row = claim_lane.owned(session, target.lane, row_id, started.execution_token)
        if row is None:
            return None
        target.lane.set_token(row, None)
        state = target.get_state(row)
        if failure is not None:
            outcome = after_failure(state, failure, now=finished, policy=policy, rng=rng)
            target.record_failure(session, row, failure)
        elif billed is None:
            outcome = after_no_data(state, anchor=started.anchor, now=finished, policy=policy)
        else:
            outcome = after_billed(state)
            target.apply_billed(session, row, billed, finished)
        row.cost_reconciliation_status = outcome.status
        row.cost_next_attempt_at = outcome.next_attempt_at
        target.set_state(row, outcome.state)
        session.add(row)
        session.commit()
    if outcome.status == ERROR:
        logger.error(
            "Azure cost reconciliation for %s %s ended as error (%s): %s",
            target.label,
            row_id,
            outcome.state.get("terminal_reason"),
            outcome.state.get("error"),
        )
    return outcome


__all__ = [
    "AttemptOutcome",
    "CLAIM_SECONDS",
    "CostRetryPolicy",
    "CostTarget",
    "ERROR",
    "PENDING",
    "STATE_KEY",
    "after_billed",
    "after_failure",
    "after_no_data",
    "backoff_seconds",
    "first_attempt_at",
    "is_permanent",
    "reconcile_once",
    "start_attempt",
]
