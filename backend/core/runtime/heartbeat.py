"""The timer heartbeat: renewal that does not depend on work making progress.

The failure this exists to kill: a worker alive inside one long statement
starved its own lease, because renewal was driven by progress callbacks and
the work had no callback to make. The recovery sweep then dispatched a SECOND
worker onto the same merge, and its writes blocked on the first one's locks.

So the beat runs on a timer thread, on its own connection, and it does not
care what the worker is doing. Six properties are non-negotiable, because
each one was a distinct production failure:

1. **Its own dedicated engine.** Liveness must not queue behind the work it
   reports on.
2. **Beat failures escalate**: DEBUG, then WARNING, then ERROR naming the run.
   Never silent. Three subsystems swallowed heartbeat failure at DEBUG, which
   prod does not emit.
3. **The beat never exits on cancellation.** Cancellation is delivered to the
   work, not to the heartbeat. Killing the beat on cancel is what produced
   "the row reads cancelled and the worker is still committing deletes": the
   lease expired under a live worker, the sweep terminalized the row, and the
   single-flight index freed up for a concurrent run.
4. **The beat detects lease loss** and reports it to the worker instead of
   silently no-opping.
5. **The beat detects the deadline** and reports it, so the worker gets a
   cooperative unwind before the sweep terminalizes it.
6. **The beat writes the liveness clock and nothing else.** Renewal never
   touches progress.
"""

from __future__ import annotations

import contextvars
import json
import logging
import sys
import threading
import traceback
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, cast

from sqlalchemy import text as sa_text
from sqlalchemy import update
from sqlalchemy.engine import CursorResult

from backend.core.runtime.contract import RunKind, run_column
from backend.core.runtime.lease import RunLeaseLost
from backend.core.runtime.sessions import SessionFactory, heartbeat_session
from backend.models.base import utcnow

logger = logging.getLogger(__name__)


class RunDeadlineExceeded(RuntimeError):
    """The run passed the absolute budget it declared at enqueue."""


@dataclass
class RunLeaseHandle:
    """What a worker holds while its lease is being renewed for it.

    The two events are the whole worker-facing API. Call :meth:`check` at any
    natural checkpoint: it is the cooperative half of a deadline, and the
    abort signal for a lease that has moved on.
    """

    kind: RunKind
    run_id: uuid.UUID
    lease_token: uuid.UUID
    lease_lost: threading.Event = field(default_factory=threading.Event)
    deadline: threading.Event = field(default_factory=threading.Event)
    terminalizing: threading.Event = field(default_factory=threading.Event)
    _beats: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def beats(self) -> int:
        """Successful renewals so far. Read by tests and by shutdown logging."""

        with self._lock:
            return self._beats

    def _record_beat(self) -> None:
        with self._lock:
            self._beats += 1

    def check(self) -> None:
        """Raise if this worker should stop. Cheap enough for a tight loop."""

        if self.lease_lost.is_set():
            raise RunLeaseLost(f"{self.kind.name} run {self.run_id} lease was superseded")
        if self.deadline.is_set():
            raise RunDeadlineExceeded(
                f"{self.kind.name} run {self.run_id} exceeded its {self.kind.max_duration} budget"
            )

    def prepare_terminalization(self) -> None:
        """Declare that this worker is about to perform its fenced terminal write.

        This is intentionally local process state, not a database transition.
        It only suppresses the harmless final heartbeat miss after this worker's
        own terminal commit. Recovery terminalizing or deleting the row without
        this declaration remains lease loss and aborts further work.
        """

        self.check()
        self.terminalizing.set()


def _beat_once(
    kind: RunKind,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    session_factory: SessionFactory,
) -> tuple[bool, Any]:
    """One renewal. Returns (still owned, deadline_at).

    Fenced like every other write (F1), and it returns ``deadline_at`` from
    the same statement so the deadline check costs no extra round trip.
    """

    now = utcnow()
    heartbeat_values = {
        "heartbeat_at": now,
        "lease_expires_at": now + kind.lease_ttl,
    }
    if hasattr(kind.model, "active_stage_heartbeat_at"):
        heartbeat_values["active_stage_heartbeat_at"] = now
    with session_factory() as session:
        result = cast(
            "CursorResult[Any]",
            session.execute(
                update(kind.model)
                .where(run_column(kind, "id") == run_id)
                .where(run_column(kind, "lease_token") == lease_token)
                .where(run_column(kind, kind.status_field).in_(kind.statuses.claimed))
                .values(**heartbeat_values)
                .returning(
                    run_column(kind, "deadline_at"),
                    run_column(kind, "progress_at"),
                ),
                execution_options={"synchronize_session": False},
            ),
        )
        row = result.first()
        session.commit()
    if row is None:
        return False, None
    progress_at = row[1]
    try:
        stalled = (
            progress_at is not None
            and getattr(kind, "stall_after", None) is not None
            and (now - _as_utc(progress_at)) > kind.stall_after / 2
            and hasattr(kind.model, "execution_options")
        )
    except TypeError:
        stalled = False
    if stalled:
        _dump_live_stacks(kind, run_id, lease_token, session_factory, now)
    return True, row[0]


def _as_utc(value: Any) -> Any:
    from datetime import timezone

    if getattr(value, "tzinfo", None) is None and hasattr(value, "replace"):
        return value.replace(tzinfo=timezone.utc)
    return value


def _dump_live_stacks(
    kind: RunKind,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    session_factory: SessionFactory,
    now: Any,
) -> None:
    """Write every live thread's stack into the run row while progress stalls.

    Console log streaming on the worker fleet is unreliable; the database is
    not. When a run has been silent past half its stall window, the beat -
    which is already alive and writing - snapshots the process's stacks into
    ``execution_options['live_stacks']`` so a silent-death post-mortem reads
    the culprit straight off the run row (Aug 31 2026: a games attempt burned
    a CPU core off-database for 12+ minutes and died namelessly).
    """

    try:
        beat_thread = threading.get_ident()
        stacks = {
            str(thread_id): "".join(traceback.format_stack(frame))[-3000:]
            for thread_id, frame in sys._current_frames().items()
            if thread_id != beat_thread
        }
        payload = json.dumps({"at": now.isoformat(), "stacks": stacks})
        with session_factory() as session:
            session.execute(
                sa_text(
                    f"UPDATE {kind.model.__tablename__} "  # noqa: S608 - table name from code, not input
                    "SET execution_options = jsonb_set("
                    "coalesce(execution_options, '{}'::jsonb), "
                    "'{live_stacks}', cast(:payload as jsonb)) "
                    "WHERE id = :run_id AND lease_token = :lease_token"
                ),
                {
                    "payload": payload,
                    "run_id": str(run_id),
                    "lease_token": str(lease_token),
                },
            )
            session.commit()
    except Exception:  # noqa: BLE001 - telemetry must never fail the beat
        logger.debug("run %s %s live-stack dump failed", kind.name, run_id, exc_info=True)


@contextmanager
def run_lease(
    kind: RunKind,
    run_id: uuid.UUID,
    *,
    lease_token: uuid.UUID,
    session_factory: SessionFactory | None = None,
    interval: float | None = None,
) -> Iterator[RunLeaseHandle]:
    """Renew this run's lease on a timer for the duration of the block.

    Adoption is two lines around whatever the actor already does::

        with run_lease(KIND, run_id, lease_token=claim.lease_token) as lease:
            do_the_work(lease)

    The thread is a daemon, so an abandoned beat can never keep a worker
    process alive, and it runs inside a copy of the caller's context so branch
    and tenant scope are the same as the work's. Without that copy the beat
    would run in Main scope, the branch write guard would filter its UPDATE to
    zero rows, and a healthy run would report its own lease as lost.
    """

    factory = session_factory or heartbeat_session
    beat_seconds = interval if interval is not None else kind.heartbeat_seconds()
    handle = RunLeaseHandle(kind=kind, run_id=run_id, lease_token=lease_token)
    stop = threading.Event()
    context = contextvars.copy_context()

    def beat() -> None:
        consecutive_failures = 0
        reported_loss = False
        # The actor-side claim has just renewed the lease. Waiting one normal
        # interval avoids an immediate redundant write and lets short jobs
        # terminalize without racing a heartbeat they never needed.
        while not stop.wait(beat_seconds):
            try:
                owned, deadline_at = _beat_once(kind, run_id, lease_token, factory)
                consecutive_failures = 0
            except Exception:  # noqa: BLE001 - any DB failure is a missed beat
                consecutive_failures += 1
                # Escalate rather than swallow: one missed beat is noise,
                # three in a row means this run is about to be declared dead
                # and somebody needs to see the run id.
                if consecutive_failures == 1:
                    logger.debug("run %s %s heartbeat failed", kind.name, run_id, exc_info=True)
                elif consecutive_failures == 2:
                    logger.warning("run %s %s heartbeat failed twice in a row", kind.name, run_id)
                else:
                    logger.error(
                        "run %s %s heartbeat has failed %d times in a row; the lease will "
                        "expire and recovery will reclaim this run",
                        kind.name,
                        run_id,
                        consecutive_failures,
                        exc_info=True,
                    )
            else:
                if owned:
                    handle._record_beat()
                    if (
                        deadline_at is not None
                        and utcnow() > deadline_at
                        and (not handle.deadline.is_set())
                    ):
                        handle.deadline.set()
                        logger.warning(
                            "run %s %s passed its %s budget; unwinding",
                            kind.name,
                            run_id,
                            kind.max_duration,
                        )
                elif handle.terminalizing.is_set():
                    # This worker has reached its final fenced write. Its own
                    # successful commit clears the token before the context
                    # manager has a chance to stop this thread.
                    return
                elif not reported_loss:
                    # Reported once, then the loop keeps running: this
                    # thread's lifetime belongs to the context manager and to
                    # nothing else. A beat that returns on a condition it
                    # observed is exactly the pattern that left three
                    # subsystems renewing nobody's lease.
                    reported_loss = True
                    handle.lease_lost.set()
                    logger.error(
                        "run %s %s lost its lease; another worker owns it now",
                        kind.name,
                        run_id,
                    )

    thread = threading.Thread(
        target=lambda: context.run(beat),
        name=f"run-lease-{kind.name}-{run_id}",
        daemon=True,
    )
    thread.start()
    try:
        yield handle
    finally:
        stop.set()
        thread.join(timeout=beat_seconds + 5)


__all__ = ["RunDeadlineExceeded", "RunLeaseHandle", "run_lease"]
