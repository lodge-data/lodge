"""Claim-and-schedule primitives for modeling work that only claims dispatch.

A lane is one kind of delayed Azure work on one table: cost reconciliation of a
run or deployment, the status check of an active run, or a deployment's
provisioning and stop. Retrying by enqueueing a delayed successor while the
recovery sweep also re-dispatched quiet rows multiplied message chains
without bound. Each lane instead keeps its schedule on the row
and lets exactly one message own the row at a time:

- ``claim_due`` takes due rows under ``FOR UPDATE SKIP LOCKED``, records a
  fresh token on each, pushes its schedule past a dispatch lease and returns
  the tokens. The caller enqueues one message per claim. ``claim_row`` is the
  same claim for one row, used right after a user action so it does not wait
  for the next sweep.
- ``begin`` lets a delivery start only while the row still holds its token,
  and swaps in a token private to this execution. A duplicate of the message,
  or one that arrives after the sweep re-dispatched a lapsed claim, finds a
  token it does not hold and returns without calling Azure.
- ``owned`` re-reads the row under lock for every later write and returns it
  only while the execution token is still there, so an attempt that outlived
  its lease cannot overwrite the newer one.
- An attempt ends either with ``release`` (the lane is finished with the row)
  or with ``pass_on``, which rotates the token to a delayed successor message
  in the same transaction. The sweep only recovers a row whose successor did
  not start within a grace window; whichever of the two arrives second finds a
  token it does not hold.

Rows are claimed only inside the branch the caller selected (exact scope),
because the branch write guard refuses a mutation of another branch's row.
"""

from __future__ import annotations

import logging
import random
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.base import utcnow

logger = logging.getLogger(__name__)

#: Statuses an Azure control-plane failure cannot fix by retrying the same call.
AUTH_REJECTION_STATUSES = frozenset({401, 403})


@dataclass(frozen=True)
class ClaimLane:
    """How one kind of delayed work keeps its schedule and claim on a table."""

    label: str
    model: type[Any]
    #: Attribute name of the timestamp column saying when the row is next due.
    next_at: str
    #: Attribute name of the status column, and the statuses this lane dispatches.
    status_attr: str
    statuses: frozenset[str]
    get_token: Callable[[Any], str | None]
    set_token: Callable[[Any, str | None], None]
    #: True when a dispatched-status row with no schedule is due now (an active
    #: row nothing has dispatched yet); False when it is not scheduled at all.
    null_is_due: bool = False

    def dispatched(self) -> ColumnElement[bool]:
        """SQL filter for the lane's statuses, spelled as equalities.

        An ``IN`` list renders as an array comparison, which row security keeps
        from driving an index scan (``backend.core.db.tenant_policies``).
        """

        column = col(getattr(self.model, self.status_attr))
        return or_(*(column == status for status in sorted(self.statuses)))

    def due(self, now: datetime) -> ColumnElement[bool]:
        column = col(getattr(self.model, self.next_at))
        if self.null_is_due:
            return or_(column.is_(None), column <= now)
        return column <= now

    def dispatches(self, row: Any) -> bool:
        return getattr(row, self.status_attr) in self.statuses


@dataclass(frozen=True)
class Claim:
    """One dispatch: the row, the token its message must carry, and the row status
    read under the claim (it picks the actor)."""

    row_id: uuid.UUID
    token: str
    status: str


#: Token prefixes. A dispatch token belongs to a message waiting in the queue;
#: an execution token belongs to an attempt that has started.
DISPATCH = "d"
EXECUTION = "x"
_SUCCESSORS = "claim_lane_successors"


def _mint(
    session: Session,
    lane: ClaimLane,
    row: Any,
    now: datetime,
    lease_seconds: float,
    kind: str = DISPATCH,
) -> str:
    token = kind + uuid.uuid4().hex[1:]
    lane.set_token(row, token)
    setattr(row, lane.next_at, now + timedelta(seconds=lease_seconds))
    session.add(row)
    return token


def _claim(session: Session, lane: ClaimLane, row: Any, now: datetime, lease: int) -> Claim:
    token = _mint(session, lane, row, now, lease)
    return Claim(row_id=row.id, token=token, status=getattr(row, lane.status_attr))


def claim_due(
    session: Session, lane: ClaimLane, *, now: datetime, limit: int, lease_seconds: int
) -> list[Claim]:
    """Claim up to ``limit`` due rows in the selected branch.

    Commits the claims; the caller enqueues exactly one message per claim. A
    claim whose message is lost lapses after ``lease_seconds`` and is claimed
    again with a new token, which strands any late copy of the old message.
    """

    if limit <= 0:
        return []
    order = col(getattr(lane.model, lane.next_at)).asc()
    rows = session.exec(
        select(lane.model)
        .where(lane.dispatched(), lane.due(now), exact_branch_scope_clause(lane.model))
        .order_by(order.nulls_first() if lane.null_is_due else order)
        .limit(limit)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    ).all()
    if not rows:
        session.rollback()
        return []
    claims = [_claim(session, lane, row, now, lease_seconds) for row in rows]
    session.commit()
    return claims


def claim_row(
    session: Session, lane: ClaimLane, row_id: uuid.UUID, *, now: datetime, lease_seconds: int
) -> Claim | None:
    """Claim one row now if it is due; None when it is not due or another claim holds it."""

    row = session.exec(
        select(lane.model)
        .where(
            lane.model.id == row_id,
            lane.dispatched(),
            lane.due(now),
            exact_branch_scope_clause(lane.model),
        )
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        session.rollback()
        return None
    claim = _claim(session, lane, row, now, lease_seconds)
    session.commit()
    return claim


def begin(
    session: Session,
    lane: ClaimLane,
    row_id: uuid.UUID,
    claim_token: str | None,
    *,
    now: datetime,
    lease_seconds: int,
) -> tuple[Any, str] | None:
    """Take ownership of a dispatched claim; returns ``(locked row, execution token)``.

    Does not commit: the caller adds its own start writes and commits. None
    (after a rollback) means this delivery must not act: no token (a message
    from before claims existed), a token the row no longer holds (a duplicate
    or a re-dispatched claim), or a row the lane no longer dispatches.
    """

    row = session.get(lane.model, row_id, with_for_update=True, populate_existing=True)
    if (
        row is None
        or claim_token is None
        or not lane.dispatches(row)
        or lane.get_token(row) != claim_token
    ):
        session.rollback()
        logger.debug("Dropping unclaimed %s delivery for %s", lane.label, row_id)
        return None
    _forget_successors(session)
    return row, _mint(session, lane, row, now, lease_seconds, EXECUTION)


def begin_attempt(
    session_factory: Callable[[], AbstractContextManager[Session]],
    lane: ClaimLane,
    row_id: uuid.UUID,
    claim_token: str | None,
    *,
    lease_seconds: int,
) -> str | None:
    """``begin`` in its own committed transaction; the execution token, or None to drop."""

    with session_factory() as session:
        begun = begin(session, lane, row_id, claim_token, now=utcnow(), lease_seconds=lease_seconds)
        if begun is None:
            return None
        session.commit()
        return begun[1]


def owned(session: Session, lane: ClaimLane, row_id: uuid.UUID, token: str) -> Any | None:
    """Lock the row for a write by the attempt holding ``token``; None when it lost the claim."""

    row = session.get(lane.model, row_id, with_for_update=True, populate_existing=True)
    if row is None or lane.get_token(row) != token:
        session.rollback()
        logger.warning("Discarding %s write for %s: its claim lapsed", lane.label, row_id)
        return None
    _forget_successors(session)
    return row


def _forget_successors(session: Session) -> None:
    """Drop successors a failed earlier transaction on this session recorded but never sent."""

    info = getattr(session, "info", None)
    if info is not None:
        info.pop(_SUCCESSORS, None)


def is_waiting(token: str | None) -> bool:
    """True when no attempt is running: nothing holds the row, or only a queued message does."""

    return token is None or token.startswith(DISPATCH)


def release(lane: ClaimLane, row: Any, next_at: datetime | None) -> None:
    """End the attempt holding the row: clear its token and set when it is next due."""

    lane.set_token(row, None)
    setattr(row, lane.next_at, next_at)


@dataclass(frozen=True)
class Successor:
    """The next message an attempt hands its row to, sent once the attempt commits."""

    row_id: uuid.UUID
    token: str
    status: str
    delay_seconds: float


def pass_on(
    session: Session, lane: ClaimLane, row: Any, delay_seconds: float, *, grace_seconds: int
) -> None:
    """End the attempt by handing the row to a delayed successor message.

    Rotates the token in the attempt's own transaction, so the successor is the
    only message that can act next; ``commit_and_send`` enqueues it after the
    commit. The row falls due for the sweep only ``grace_seconds`` after the
    successor should have started, which recovers a successor that was lost
    and, by rotating the token again, strands it if it shows up later.
    """

    now = utcnow()
    token = _mint(session, lane, row, now, delay_seconds + grace_seconds)
    successor = Successor(
        row_id=row.id,
        token=token,
        status=getattr(row, lane.status_attr),
        delay_seconds=delay_seconds,
    )
    session.info.setdefault(_SUCCESSORS, []).append(successor)


def commit_and_send(session: Session, send: Callable[[Successor], None]) -> None:
    """Commit, then enqueue the successors ``pass_on`` recorded in this transaction."""

    session.commit()
    for successor in session.info.pop(_SUCCESSORS, []):
        send(successor)


def backoff_seconds(
    failures: int,
    retry_after: float | None,
    *,
    base_seconds: int,
    cap_seconds: int,
    rng: Callable[[], float] = random.random,
) -> int:
    """Exponential delay with equal jitter, never shorter than ``Retry-After``.

    Jitter spreads rows that failed together (one throttling burst) so they do
    not retry as a herd and get throttled again.
    """

    ceiling = min(base_seconds * 2 ** max(failures - 1, 0), cap_seconds)
    jittered = ceiling / 2 + rng() * ceiling / 2
    return max(1, int(max(jittered, retry_after or 0)))


#: Azure answers that say "try again": timeouts, conflicts, throttling.
_TRANSIENT_AZURE_STATUSES = frozenset({408, 409, 429})


def is_transient_azure_status(status_code: int) -> bool:
    """True when an Azure HTTP status may succeed on retry (server errors included)."""

    return status_code >= 500 or status_code in _TRANSIENT_AZURE_STATUSES


def is_auth_rejection(exc: BaseException) -> bool:
    """True when Azure refused the caller's identity, which no retry can change."""

    return getattr(exc, "status_code", None) in AUTH_REJECTION_STATUSES


__all__ = [
    "AUTH_REJECTION_STATUSES",
    "Claim",
    "ClaimLane",
    "backoff_seconds",
    "begin",
    "begin_attempt",
    "claim_due",
    "claim_row",
    "is_auth_rejection",
    "is_transient_azure_status",
    "owned",
    "DISPATCH",
    "EXECUTION",
    "Successor",
    "commit_and_send",
    "is_waiting",
    "pass_on",
    "release",
]
