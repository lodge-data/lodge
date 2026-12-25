"""Return an access-contended materialization to its durable queue, with backoff.

A leased run already waits in line for its project's access-input fence
(``materialization.input_writes``). When the fence stays held past that wait
(an access re-check holding it for minutes), the run refunds the attempt and
hands itself back. Offered again at once, it would claim, prepare and wait
again for as long as the contention lasts. So each hand-back of the run doubles the wait
before recovery offers it again, from ``FIRST_RETRY`` up to ``MAX_RETRY``.
The bound keeps the run prompt: once the fence frees, it is offered within
``MAX_RETRY`` plus one dispatch-loop interval.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

from sqlalchemy import func, or_, select, update
from sqlmodel import Session, col

from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun as Run

FIRST_RETRY = timedelta(seconds=10)
MAX_RETRY = timedelta(minutes=2)
CONTENTION_REASON = "Waiting for access input changes"


def contention_backoff(deferrals: int) -> timedelta:
    """The wait before offer ``deferrals + 1`` after that many hand-backs."""

    if deferrals < 1:
        raise ValueError("a backoff follows at least one hand-back")
    # The doubling passes MAX_RETRY by the fifth hand-back; bounding the
    # exponent keeps the product small for a run that contends for days.
    return min(FIRST_RETRY * 2 ** min(deferrals - 1, 8), MAX_RETRY)


def record_materialization_input_contention(*, run_id: uuid.UUID, lease_token: uuid.UUID) -> None:
    import backend.workers.runtime as runtime

    # The failed work session has already closed and rolled back its outputs.
    with runtime.get_session() as session:
        deferred = defer_materialization_input_contention(
            session, run_id=run_id, lease_token=lease_token
        )
        session.commit()
    logging.getLogger(__name__).info(
        "materialization %s access contention deferred=%s", run_id, deferred
    )


def defer_materialization_input_contention(
    session: Session, *, run_id: uuid.UUID, lease_token: uuid.UUID
) -> bool:
    """Refund exactly this live attempt and schedule its next offer.

    Source, actor and progress are unchanged. Only this attempt's lease holder
    reaches here, so the counter read below cannot move before the fenced
    update writes it.
    """

    deferrals = 1 + (
        session.scalar(
            select(col(Run.contention_deferrals)).where(
                col(Run.id) == run_id, col(Run.lease_token) == lease_token
            )
        )
        or 0
    )
    result = session.execute(
        update(Run)
        .where(
            col(Run.id) == run_id,
            col(Run.lease_token) == lease_token,
            col(Run.status).in_(("running", "stalled")),
            col(Run.cancel_requested_at).is_(None),
            col(Run.lease_expires_at) > func.statement_timestamp(),
            or_(col(Run.deadline_at).is_(None), col(Run.deadline_at) > func.statement_timestamp()),
        )
        .values(
            status="queued",
            lease_token=None,
            lease_expires_at=None,
            attempt_count=func.greatest(col(Run.attempt_count), 1) - 1,
            dispatch_expires_at=None,
            contention_deferrals=deferrals,
            dispatch_not_before=func.statement_timestamp() + contention_backoff(deferrals),
            blocked_reason=CONTENTION_REASON,
            failure_kind=None,
        )
        .returning(col(Run.id)),
        execution_options={"synchronize_session": False},
    )
    return result.first() is not None
