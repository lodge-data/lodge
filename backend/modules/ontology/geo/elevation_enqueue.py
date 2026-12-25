"""Asking for a ground-elevation fill without doing any of it in the transaction.

TWO PROPERTIES, AND THEY ARE THE WHOLE MODULE.

AFTER COMMIT. A message about a row that is not visible yet is a worker racing
the transaction that produced it: the actor opens its own session, sees no
unfilled placement, and returns having done nothing, while the row it was sent
for is committed a millisecond later and waits for an edit that may never come.
So the send is deferred to the commit that made the rows real, and a
transaction that rolls back sends nothing -- which is correct, because the rows
it was about do not exist.

COALESCED PER PROJECT. The write path reaches here once per placement batch and
a merge can walk 100k rows, so an un-coalesced enqueue is 100k messages describing
one piece of work -- the storm the fetch ban existed to prevent, relocated from
the DEM host to the broker. One project is one message per transaction however
many rows moved, because the actor's unit of work is "this project has unfilled
placements", which is true once no matter how many times it is said.

The message is a HINT, never a contract. Redis being down, the broker refusing,
a worker never starting: none of them may fail the ontology write that
triggered this, because the elevation is an enrichment of a placement and the
placement is the thing the user asked for. A dropped hint costs convergence,
which the next write or the ops backfill restores.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

from sqlalchemy import event
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id

logger = logging.getLogger(__name__)

#: Where the pending project ids live between the request to fill and the
#: commit that makes them real. On ``session.info`` rather than in a module
#: global because two sessions in one process are two transactions, and a
#: global would let one commit send the other's messages.
_PENDING_KEY = "lodge_pending_ground_elevation_fills"


def request_ground_elevation_fill(session: Session, project_id: uuid.UUID) -> None:
    """Ask for this project's missing elevations to be filled after commit.

    Idempotent within a transaction: calling it once per row and calling it
    once per batch produce the same single message.
    """

    pending: set[uuid.UUID] = session.info.setdefault(_PENDING_KEY, set())
    if not pending:
        # Registered on the FIRST request only, and cleared by the listener, so
        # a long-lived session that commits many times gets one listener per
        # transaction rather than one per row for the life of the session.
        event.listen(session, "after_commit", _send_pending, once=True)
    pending.add(project_id)


def _send_pending(session: Session) -> None:
    """Send one message per project whose placements just changed.

    NOTHING ESCAPES THIS FUNCTION. It runs inside SQLAlchemy's after-commit
    processing, so an exception here surfaces to the caller of ``commit()`` --
    a caller whose transaction has already succeeded and whose placements are
    already durable. Guarding only inside ``_send`` would leave everything
    around it -- an import that fails, a broker object that raises on
    attribute access -- able to turn a committed ontology write into an error
    the user sees. One project's failure also may not stop another's, which is
    why the guard is per project rather than around the loop.
    """

    pending: set[uuid.UUID] = session.info.pop(_PENDING_KEY, set())
    for project_id in sorted(pending, key=str):
        try:
            _send(project_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "could not enqueue a ground elevation fill for project %s: %s",
                project_id,
                type(exc).__name__,
            )


def enqueue_project_geo_refresh(project_id: uuid.UUID) -> None:
    """Ask the worker to bring this project's geographic read model current.

    Sent IMMEDIATELY rather than after commit, which is the opposite of the
    write path's rule and correct for the opposite reason. The write path
    defers because its message is about rows that are not visible yet; this
    caller is a READ, and what it is reporting -- that the projection's
    placement is stale -- is already true and already visible. Waiting for a
    commit that a GET may never make would drop the message entirely.

    Same actor as the write path's fill: one worker-side entry point for "make
    this project's geographic read model current", not two mechanisms that can
    drift.
    """

    _send(project_id)


def _send(project_id: uuid.UUID) -> None:
    try:
        if not claim_fill_queue(project_id, current_project_branch_id()):
            return
        from backend.workers.geo_elevation import fill_ground_elevations

        fill_ground_elevations.send(str(project_id))
    except Exception as exc:  # noqa: BLE001
        # Never the caller's problem. The transaction is already committed and
        # the placements are correct; only the enrichment is delayed.
        logger.warning(
            "could not enqueue a ground elevation fill for project %s: %s",
            project_id,
            type(exc).__name__,
        )


# ACROSS TRANSACTIONS, ONE QUEUED AND ONE RUNNING. Coalescing per transaction
# is not enough: every geo write commit and every stale geographic read asks
# again, and each message re-places the whole projection and rebuilds its
# artifact. Without the slots, several fills of one project run at once
# across the worker processes, each re-placing every node. A request while one is queued is already
# answered by it; a fill that starts while another runs waits for it.
_QUEUED_KEY = "lodge:ground-elevation-fill:queued:{project}:{branch}"
_RUNNING_KEY = "lodge:ground-elevation-fill:running:{project}:{branch}"
#: Bounds a slot a lost message or a killed worker never releases. A fill's
#: actor time limit is 30 minutes.
_SLOT_TTL_SECONDS = 30 * 60


def _keys(project_id: uuid.UUID, branch_id: uuid.UUID | None) -> tuple[str, str]:
    values = {"project": project_id, "branch": branch_id or "main"}
    return _QUEUED_KEY.format(**values), _RUNNING_KEY.format(**values)


def claim_fill_queue(project_id: uuid.UUID, branch_id: uuid.UUID | None) -> bool:
    """Whether to queue a fill: False when one for this project is already queued.

    Redis being unavailable answers True: a duplicate fill costs work, a
    dropped one costs convergence.
    """

    queued, _running = _keys(project_id, branch_id)
    try:
        from backend.core.clients.redis import get_redis

        return bool(get_redis().set(queued, "1", nx=True, ex=_SLOT_TTL_SECONDS))
    except Exception:  # noqa: BLE001
        logger.warning("ground elevation fill coalescing unavailable for project %s", project_id)
        return True


FillTurn = Literal["run", "wait", "covered"]


@contextmanager
def fill_slot(project_id: uuid.UUID, branch_id: uuid.UUID | None) -> Iterator[FillTurn]:
    """Take this project's single running fill.

    Yields ``"run"`` while holding it; holding it releases the queued slot, so
    a write that lands while this fill runs queues exactly one follow-up.
    Another fill running yields ``"wait"`` if this message took the queued slot
    (send it again later), or ``"covered"`` if a queued fill already exists
    (drop it: that fill does this work).
    """

    queued, running = _keys(project_id, branch_id)
    token = uuid.uuid4().hex
    try:
        from backend.core.clients.redis import get_redis

        redis_client = get_redis()
        if not redis_client.set(running, token, nx=True, ex=_SLOT_TTL_SECONDS):
            took_queue = redis_client.set(queued, "1", nx=True, ex=_SLOT_TTL_SECONDS)
            yield "wait" if took_queue else "covered"
            return
        redis_client.delete(queued)
    except Exception:  # noqa: BLE001
        logger.warning("ground elevation fill slot unavailable for project %s", project_id)
        yield "run"
        return
    try:
        yield "run"
    finally:
        try:
            if redis_client.get(running) in (token, token.encode()):
                redis_client.delete(running)
        except Exception:  # noqa: BLE001
            logger.warning("ground elevation fill slot for project %s not released", project_id)


__all__ = ["claim_fill_queue", "fill_slot", "request_ground_elevation_fill"]
