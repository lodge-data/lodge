"""Live stage progress for entity-resolution runs.

The resolution pipeline runs inside one long database transaction, so nothing
it writes is visible until the run commits. Progress therefore goes through
this reporter, which UPDATEs ``entity_resolution_runs.progress`` in a short,
separately committed session per write -- the admin UI polls the run row and
sees stage transitions and scoring counts mid-run.

Cancellation rides the same writes: each progress write first re-reads the
run's ``status`` in its short session, and a ``cancelling``/``cancelled``
status raises :class:`ResolutionRunCancelled` so the pipeline unwinds at the
next stage boundary or scoring batch. This mirrors the extraction-batch
pattern where pause/cancel flow through the status column the runner re-reads.

Lock discipline: the progress write UPDATEs the same run row the pipeline
eventually finalizes. If the pipeline's transaction already held that row's
lock, the side-session write would wait on it forever (the pipeline cannot
commit while its own thread is blocked in the write) -- a self-deadlock. The
runner therefore commits every run-row mutation before progress writes begin
and stops progress writes before the finalize mutations; this reporter only
ever issues a single-row SELECT + UPDATE.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from time import monotonic
from typing import Any, Literal

from sqlalchemy import select, update
from sqlmodel import Session, col

from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLED,
    RESOLUTION_RUN_CANCELLING,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.runs.run_leases import (
    ResolutionRunLeaseLost,
    heartbeat_resolution_run,
)
from backend.modules.ontology.identity_resolution.types import ResolutionRunCancelled

logger = logging.getLogger(__name__)

# The operator-facing stages of one resolution run, in execution order. Stages
# a strategy skips (e.g. no embedding lane, deterministic-only scoring) simply
# never appear; the indexes stay fixed so the progress bar never moves backward.
RESOLUTION_PROGRESS_STAGES: tuple[str, ...] = (
    "preflight",
    "embedding",
    "blocking",
    "scoring",
    "decisions",
    "apply",
    "finalize",
)
_SCORING_STAGE = "scoring"
_EMBEDDING_STAGE = "embedding"
# Terminal pseudo-stage for cancelled runs; not part of the execution order.
CANCELLED_STAGE = "cancelled"
_CANCEL_REQUESTED_STATUSES = (RESOLUTION_RUN_CANCELLING, RESOLUTION_RUN_CANCELLED)

SessionFactory = Callable[[], AbstractContextManager[Session]]
PreflightOperation = Literal[
    "identity_statistics",
    "identifier_claim_backfill",
    "embedding_backfill",
    "active_entity_count",
    "activation_candidates",
]
_PREFLIGHT_OPERATION_DISPLAY: dict[PreflightOperation, tuple[str, str]] = {
    "identity_statistics": ("Refreshing identity statistics", "rows"),
    "identifier_claim_backfill": ("Backfilling identifier claims", "rows"),
    "embedding_backfill": ("Backfilling entity embeddings", "entities"),
    "active_entity_count": ("Counting active entities", "entities"),
    "activation_candidates": ("Evaluating activation candidates", "candidates"),
}


def cancelled_progress_payload() -> dict[str, Any]:
    """The terminal progress payload for a cancelled run.

    Shared by the reporter (worker abort) and the API (direct queued->cancelled
    flip) so both write the same shape.
    """

    return {
        "stage": CANCELLED_STAGE,
        "stage_index": 0,
        "stage_total": len(RESOLUTION_PROGRESS_STAGES),
        "detail": {},
        "updated_at": utcnow().isoformat(),
    }


class ResolutionRunProgress:
    """Thread-safe stage/count reporter for one resolution run.

    Stage transitions write immediately; scoring-count increments are throttled
    to ``min_write_interval_sec`` so per-pair adjudicator completions (which can
    arrive several times a second from the judge's thread pool) do not hammer
    the database. A failed progress write is logged and dropped -- progress is
    operator telemetry and must never abort a multi-hour run. A detected cancel
    request, by contrast, RAISES :class:`ResolutionRunCancelled` out of the
    reporting call so the pipeline aborts.
    """

    def __init__(
        self,
        *,
        run_id: uuid.UUID,
        session_factory: SessionFactory,
        min_write_interval_sec: float = 2.0,
        lease_token: uuid.UUID | None = None,
    ) -> None:
        self._run_id = run_id
        self._session_factory = session_factory
        self._min_write_interval_sec = min_write_interval_sec
        self._lock = threading.Lock()
        self._stage = ""
        self._pairs_total = 0
        self._pairs_scored = 0
        self._entities_embedded = 0
        self._entities_total = 0
        self._operation = ""
        self._operation_label = ""
        self._operation_completed: int | None = None
        self._operation_total: int | None = None
        self._operation_unit = ""
        self._operation_started_at = ""
        self._pass_number = 0
        self._pass_total = 0
        self._resume_floor: dict[str, Any] = self._load_persisted_progress()
        self._last_write_monotonic = 0.0
        self._lease_token = lease_token

    def begin_pass(self, pass_number: int, *, pass_total: int) -> None:
        """Start one child pass while preserving the root run as controller."""

        with self._lock:
            self._pass_number = pass_number
            self._pass_total = pass_total
            self._stage = ""
            self._pairs_total = 0
            self._pairs_scored = 0
            self._entities_embedded = 0
            self._entities_total = 0
            self._clear_operation_locked()
            previous_detail = dict(self._resume_floor.get("detail") or {})
            if int(previous_detail.get("pass_number") or 0) != pass_number:
                self._resume_floor = {}

    def stage(self, name: str) -> None:
        """Enter ``name``; writes immediately, no-op when already in it."""

        with self._lock:
            if name == self._stage:
                return
            self._stage = name
            self._write_locked()

    def checkpoint(self) -> None:
        """Probe cancellation and refresh progress within a long-running stage."""

        with self._lock:
            self._write_locked()

    def operation_start(
        self,
        operation: str,
        *,
        label: str,
        unit: str,
        total: int | None = None,
    ) -> None:
        """Publish the concrete work currently running inside a coarse stage.

        Counts are included only when a denominator is genuinely known. A
        database operation that runs as one set-based statement therefore gets
        an honest label and start time, not a fabricated percentage.
        """

        with self._lock:
            self._operation = operation
            self._operation_label = label
            self._operation_completed = 0 if total is not None else None
            self._operation_total = total
            self._operation_unit = unit
            self._operation_started_at = utcnow().isoformat()
            self._write_locked()

    def operation_progress_set(self, completed: int) -> None:
        """Record absolute progress through the current operation.

        Every call writes (no throttle): batched database work calls this once
        per batch, seconds apart, and each write is also the cooperative
        cancel probe -- skipping one would let a cancelled run keep rewriting
        the table for another batch.
        """

        with self._lock:
            if not self._operation:
                return
            completed = max(completed, 0)
            if self._operation_total is not None:
                completed = min(completed, self._operation_total)
            self._operation_completed = completed
            self._write_locked()

    def operation_clear(self) -> None:
        """Remove a completed substep before unrelated work begins."""

        with self._lock:
            if not self._operation:
                return
            self._clear_operation_locked()
            self._write_locked()

    def embedding_total_set(self, total: int) -> None:
        """Declare how many entities this run's embedding stage has to cover.

        Without a denominator the stage can only render as a spinner, which is
        what it did: a large embed showed "Embedding entities" and an
        elapsed clock with no way to tell 5% from 95%, or a
        slow run from a wedged one.
        """

        if total <= 0:
            return
        with self._lock:
            self._stage = _EMBEDDING_STAGE
            self._entities_total = total
            if self._operation == "embedding_backfill":
                self._operation_completed = self._entities_embedded
                self._operation_total = total
            self._write_locked()

    def embedding_progress_set(self, embedded: int) -> None:
        """Record absolute entities covered so far in the embedding stage.

        Absolute rather than incremental because the underlying refresh reports
        a running total it owns, and because embedding is resumable -- a delta
        API would double count every batch that ran before a resume.
        """

        if embedded < 0:
            return
        with self._lock:
            self._stage = _EMBEDDING_STAGE
            self._entities_embedded = max(self._entities_embedded, embedded)
            if self._operation == "embedding_backfill":
                self._operation_completed = self._entities_embedded
            self._write_locked()

    def scoring_total_add(self, count: int) -> None:
        """Grow the known scoring workload (entering the scoring stage)."""

        if count <= 0:
            return
        with self._lock:
            self._stage = _SCORING_STAGE
            self._pairs_total += count
            self._write_locked()

    def scoring_scored_add(self, count: int) -> None:
        """Record ``count`` adjudicated pairs; throttled between writes."""

        if count <= 0:
            return
        with self._lock:
            self._stage = _SCORING_STAGE
            self._pairs_scored += count
            due = (
                monotonic() - self._last_write_monotonic >= self._min_write_interval_sec
                or self._pairs_scored >= self._pairs_total
            )
            if due:
                self._write_locked()

    def partition_restored(
        self,
        *,
        scoreable_pairs: int,
    ) -> None:
        """Restore one completed shard without making progress move backward."""

        with self._lock:
            self._stage = _SCORING_STAGE
            self._pairs_total += max(scoreable_pairs, 0)
            self._pairs_scored += max(scoreable_pairs, 0)
            self._write_locked()

    def finish(self) -> None:
        """Terminal write after the run's transaction has committed."""

        with self._lock:
            self._stage = RESOLUTION_PROGRESS_STAGES[-1]
            self._clear_operation_locked()
            self._write_locked(check_cancel=False)

    def cancelled(self) -> None:
        """Terminal write after the run has been persisted as cancelled."""

        with self._lock:
            self._stage = CANCELLED_STAGE
            self._clear_operation_locked()
            self._write_locked(check_cancel=False)

    def _payload(self) -> dict[str, Any]:
        actual_stage_index = (
            RESOLUTION_PROGRESS_STAGES.index(self._stage) + 1
            if self._stage in RESOLUTION_PROGRESS_STAGES
            else 0
        )
        floor_stage_index = int(self._resume_floor.get("stage_index") or 0)
        stage_index = max(actual_stage_index, floor_stage_index)
        stage = (
            RESOLUTION_PROGRESS_STAGES[stage_index - 1]
            if 0 < stage_index <= len(RESOLUTION_PROGRESS_STAGES)
            else self._stage
        )
        detail: dict[str, Any] = {}
        if self._pass_number:
            detail = {
                "pass_number": self._pass_number,
                "pass_total": self._pass_total,
            }
        floor_detail = dict(self._resume_floor.get("detail") or {})
        pairs_total = max(self._pairs_total, int(floor_detail.get("pairs_total") or 0))
        pairs_scored = max(self._pairs_scored, int(floor_detail.get("pairs_scored") or 0))
        if pairs_total or stage == _SCORING_STAGE:
            detail.update(
                {
                    "pairs_scored": pairs_scored,
                    "pairs_total": pairs_total,
                }
            )
        entities_total = max(self._entities_total, int(floor_detail.get("entities_total") or 0))
        entities_embedded = max(
            self._entities_embedded, int(floor_detail.get("entities_embedded") or 0)
        )
        if stage == _EMBEDDING_STAGE:
            # Scoped to the embedding stage only. Carrying the entity count
            # forward the way pairs_total carries would change the payload every
            # later stage emits, and the count is only actionable while the
            # embed is what you are waiting on.
            detail.update(
                {
                    "entities_embedded": entities_embedded,
                    "entities_total": entities_total,
                }
            )
        if self._operation:
            detail.update(
                {
                    "operation": self._operation,
                    "operation_label": self._operation_label,
                    "operation_unit": self._operation_unit,
                    "operation_started_at": self._operation_started_at,
                }
            )
            if self._operation_completed is not None:
                detail["operation_completed"] = self._operation_completed
            if self._operation_total is not None:
                detail["operation_total"] = self._operation_total
        return {
            "stage": stage,
            "stage_index": stage_index,
            "stage_total": len(RESOLUTION_PROGRESS_STAGES),
            "detail": detail,
            "updated_at": utcnow().isoformat(),
        }

    def _clear_operation_locked(self) -> None:
        self._operation = ""
        self._operation_label = ""
        self._operation_completed = None
        self._operation_total = None
        self._operation_unit = ""
        self._operation_started_at = ""

    def _load_persisted_progress(self) -> dict[str, Any]:
        try:
            with self._session_factory() as session:
                payload = session.execute(
                    select(col(EntityResolutionRun.progress)).where(
                        col(EntityResolutionRun.id) == self._run_id
                    )
                ).scalar_one_or_none()
            return dict(payload or {})
        except Exception:
            logger.warning(
                "failed to load persisted resolution progress for run %s",
                self._run_id,
                exc_info=True,
            )
            return {}

    def _write_locked(self, *, check_cancel: bool = True) -> None:
        """Persist the current payload; caller holds ``self._lock``.

        Writing under the lock serializes concurrent scorer threads so a stale
        payload can never overwrite a newer one. The write is a single-row
        SELECT + UPDATE in its own committed transaction, so it stays fast.

        Every checked write doubles as the cooperative cancel probe: an
        operator cancel flips the run's status, this re-read observes it, the
        progress write is skipped, and ``ResolutionRunCancelled`` is raised to
        the reporting call site (outside the telemetry error swallow -- a
        cancel must abort the run; a broken progress write must not).
        """

        payload = self._payload()
        cancel_requested = False
        try:
            with self._session_factory() as session:
                if check_cancel:
                    current_status = session.execute(
                        select(col(EntityResolutionRun.status)).where(
                            col(EntityResolutionRun.id) == self._run_id
                        )
                    ).scalar_one_or_none()
                    cancel_requested = current_status in _CANCEL_REQUESTED_STATUSES
                if not cancel_requested:
                    if self._lease_token is not None:
                        heartbeat_resolution_run(
                            session,
                            run_id=self._run_id,
                            lease_token=self._lease_token,
                        )
                    session.execute(
                        update(EntityResolutionRun)
                        .where(EntityResolutionRun.id == self._run_id)  # type: ignore[arg-type]
                        .values(progress=payload, updated_at=utcnow())
                    )
                    session.commit()
        except ResolutionRunLeaseLost:
            raise
        except Exception:
            logger.warning(
                "failed to persist resolution run progress for run %s (stage %s)",
                self._run_id,
                payload.get("stage"),
                exc_info=True,
            )
            return
        if cancel_requested:
            raise ResolutionRunCancelled(
                f"entity resolution run {self._run_id} was cancelled by an operator"
            )
        self._last_write_monotonic = monotonic()


def start_preflight_operation(
    progress: ResolutionRunProgress | None,
    operation: PreflightOperation,
) -> None:
    """Start a known preflight substep with its stable operator-facing copy."""

    if progress is not None:
        label, unit = _PREFLIGHT_OPERATION_DISPLAY[operation]
        progress.operation_start(operation, label=label, unit=unit)


def clear_preflight_operation(progress: ResolutionRunProgress | None) -> None:
    if progress is not None:
        progress.operation_clear()


__all__ = [
    "CANCELLED_STAGE",
    "RESOLUTION_PROGRESS_STAGES",
    "ResolutionRunProgress",
    "cancelled_progress_payload",
    "clear_preflight_operation",
    "start_preflight_operation",
]
