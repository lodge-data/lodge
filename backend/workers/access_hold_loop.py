"""Clear access holds within seconds, and report how long records stay hidden.

A record hold hides a new record, or one whose classified fields changed, from
every reader until the access worker classifies it. Ordinary data writes
(pipelines, connector syncs, record edits) never asked a worker to run, so a
held record waited for the scheduler's one-minute safety-net drain, then for a
free slot on the shared ``maintenance`` queue, then behind whatever that drain
was doing: a rule application there can run for up to an hour.
The newest records of a busy project were hidden for that long.

This loop runs on its own thread and connection, like the run-dispatch sweep.
Every ``INTERVAL_SECONDS`` it reads the holds with the owner role (migration
0922 gave each one its ``created_at``), exports the number of held records and
the age of the oldest across every tenant (records waiting on a worker apart
from records waiting on a sheet re-approval), and when a held record's check is
queued sends a held-record drain on the access lane (``kick_held_records``). That
drain classifies held records only, so no rule application or refresh delays
it. The one-minute drain still runs as the safety net.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from prometheus_client import Gauge
from sqlalchemy import Engine, text

from backend.modules.permissions.data_access.work import HELD_CHECK_JOIN
from backend.workers.access_context import scheduler_access_scope

logger = logging.getLogger("lodge.scheduler.access_holds")

#: How long a write that places a hold waits, at most, before a drain is sent.
INTERVAL_SECONDS = 5.0
STATEMENT_TIMEOUT = "10s"
# Holds that writes and failed re-checks place (source_kind 'rule'); a
# maintenance quarantine waits for an owner's review by design. Records are
# counted once however many rules hold them, and split by what they wait on.
#
# A hold waits on a person when classification ran and kept it because a
# sheet's input is unreviewed (its ``access_hold_sources`` row: the sheet
# changed after it was approved) and no worker has anything left to do for it:
# its rule has no pass or approval job in flight and the record has no queued
# check. That is the product's "needs confirmation" (source_trust._to_request):
# only an approver re-approving the sheet releases it, and
# LodgeAccessReviewWaitLong warns on it.
#
# Every other hold waits on a worker, including a sheet-held record whose
# re-approval is being applied: a release that stalls there still pages.
# LodgeAccessHoldsStale reads only these. Source rows outlive released holds,
# so they are only read joined to a live hold.
_HAS_SHEET_SOURCE = (
    "EXISTS(SELECT 1 FROM lodge_private.access_hold_sources s "
    "WHERE (s.project_id, s.rule_id, s.target_kind, s.instance_id) "
    "= (h.project_id, h.rule_id, h.target_kind, h.instance_id))"
)
_RULE_SETTLING = (
    "EXISTS(SELECT 1 FROM access_work w WHERE w.project_id = h.project_id "
    "AND w.status IN ('queued', 'running', 'cancelling') AND ("
    "(w.kind IN ('rule_apply', 'rule_remove') AND w.rule_id = h.rule_id) OR "
    "(w.kind = 'input_approve' AND w.payload->>'approval_id' IN ("
    "SELECT a.id::text FROM access_input_approvals a WHERE a.rule_id = h.rule_id))))"
)
_CHECK_QUEUED = (
    "EXISTS(SELECT 1 FROM access_work w WHERE w.project_id = h.project_id "
    "AND w.kind = 'record' AND w.status = 'queued' AND w.asset_kind = h.target_kind "
    "AND w.target_id = ANY(ARRAY[CAST(h.instance_id AS text), CAST(h.target_id AS text)]))"
)
#: (worker_held, worker_oldest_s, review_held, review_oldest_s)
HOLD_STATS = text(
    "SELECT count(*) FILTER (WHERE worker_since IS NOT NULL), "
    "coalesce(extract(epoch FROM clock_timestamp() - min(worker_since)), 0), "
    "count(*) FILTER (WHERE worker_since IS NULL), "
    "coalesce(extract(epoch FROM clock_timestamp() - "
    "min(since) FILTER (WHERE worker_since IS NULL)), 0) "
    "FROM (SELECT min(h.created_at) AS since, "
    f"min(h.created_at) FILTER (WHERE NOT ({_HAS_SHEET_SOURCE} "
    f"AND NOT {_RULE_SETTLING} AND NOT {_CHECK_QUEUED})) AS worker_since "
    "FROM lodge_private.access_record_holds h "
    "WHERE h.source_kind = 'rule' AND 'read' = ANY(h.operations) "
    "GROUP BY h.project_id, h.target_kind, h.target_id, h.instance_id) held"
)
# Whether a held-record drain has anything to lease: stops at the first match.
HELD_CHECK_QUEUED = text(f"SELECT EXISTS(SELECT 1 FROM {HELD_CHECK_JOIN})")
_STOP_TIMEOUT_SECONDS = 20.0

HELD_RECORDS = Gauge(
    "lodge_access_held_records",
    "Records hidden from every reader until the access worker classifies them "
    "(review-wait records excluded).",
)
OLDEST_HOLD_SECONDS = Gauge(
    "lodge_access_oldest_hold_age_seconds",
    "Seconds the longest worker-wait record has been hidden while it waits to be classified.",
)
REVIEW_HELD_RECORDS = Gauge(
    "lodge_access_review_held_records",
    "Records hidden until an approver re-approves the changed sheet whose input holds them.",
)
OLDEST_REVIEW_HOLD_SECONDS = Gauge(
    "lodge_access_oldest_review_hold_age_seconds",
    "Seconds the longest review-wait record has been hidden waiting for a sheet re-approval.",
)
LAST_SUCCESS = Gauge(
    "lodge_access_hold_loop_last_success_timestamp_seconds",
    "Unix time the scheduler's access hold loop last completed a pass.",
)


def start_access_hold_loop(
    kick: Callable[[], bool], *, interval_seconds: float = INTERVAL_SECONDS
) -> Callable[[], None]:
    """Start the hold loop thread; return a function that stops and joins it."""

    stop = threading.Event()
    thread = threading.Thread(
        target=_run, args=(kick, stop, interval_seconds), name="access-holds", daemon=True
    )
    thread.start()

    def close() -> None:
        stop.set()
        thread.join(timeout=_STOP_TIMEOUT_SECONDS)
        if thread.is_alive():
            logger.warning("access hold loop did not stop within %.0fs", _STOP_TIMEOUT_SECONDS)

    return close


def _run(kick: Callable[[], bool], stop: threading.Event, interval: float) -> None:
    with scheduler_access_scope():
        from backend.workers.system_database import create_system_engine

        engine = create_system_engine(pool_size=1, max_overflow=0)
        try:
            while not stop.is_set():
                started = time.monotonic()
                run_pass(engine, kick)
                stop.wait(max(0.0, interval - (time.monotonic() - started)))
        finally:
            engine.dispose()


def run_pass(engine: Engine, kick: Callable[[], bool]) -> bool:
    """Read the hold stats, export them, and kick a drain when a held record's check is queued.

    Returns whether the pass completed. Never raises: a failed pass is logged
    and the next one retries.
    """
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql(f"SET statement_timeout = '{STATEMENT_TIMEOUT}'")
            held, oldest, review_held, review_oldest = connection.execute(HOLD_STATS).one()
            # A record with a queued check counts as waiting on a worker, so
            # review-wait holds alone never give a drain anything to lease.
            queued = bool(held) and connection.execute(HELD_CHECK_QUEUED).scalar_one()
            connection.rollback()
    except Exception:
        logger.exception("access hold pass failed; the next pass retries")
        return False
    HELD_RECORDS.set(held)
    OLDEST_HOLD_SECONDS.set(oldest)
    REVIEW_HELD_RECORDS.set(review_held)
    OLDEST_REVIEW_HOLD_SECONDS.set(review_oldest)
    if queued:
        try:
            kick()
        except Exception:
            logger.exception("could not queue a held-record drain; the next pass retries")
            return False
    LAST_SUCCESS.set_to_current_time()
    return True


__all__ = [
    "HELD_RECORDS",
    "INTERVAL_SECONDS",
    "LAST_SUCCESS",
    "OLDEST_HOLD_SECONDS",
    "OLDEST_REVIEW_HOLD_SECONDS",
    "REVIEW_HELD_RECORDS",
    "run_pass",
    "start_access_hold_loop",
]
