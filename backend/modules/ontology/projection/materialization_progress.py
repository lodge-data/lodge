"""Progress publication and cooperative cancellation for materialization runs."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from time import monotonic
from typing import Any, Callable

from sqlalchemy import func
from sqlmodel import col, select

from backend.core.runtime import (
    RunCancellationRequested,
    RunLeaseLost,
    report_progress,
)
from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.materialization_run_kind import (
    MATERIALIZATION_RUN_KIND,
)

logger = logging.getLogger(__name__)
_PROGRESS_PUBLISH_INTERVAL_SECONDS = 5.0


class MaterializationCancelled(Exception):
    """Raised cooperatively when an operator cancels an active run."""


class MaterializationProgress:
    """Translate stage-local counts into one monotonic run-level counter."""

    def __init__(
        self,
        session_factory: Callable[[], Any],
        *,
        run_id: uuid.UUID,
        lease_token: uuid.UUID,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._session_factory = session_factory
        self._run_id = run_id
        self._lease_token = lease_token
        self._clock = clock
        self._stage: str | None = None
        self._completed_units = 0
        self._counter_initialized = False
        self._stage_units = 0
        self._last_published_at: float | None = None
        self._stage_started_at: datetime | None = None
        self._stage_clock = 0.0
        self._phase_seconds: dict[str, float] = {}

    @property
    def work_units_done(self) -> int:
        return self._completed_units + self._stage_units

    def report(
        self,
        stage: str,
        rows_processed: int | None = None,
        rows_total: int | None = None,
    ) -> None:
        """Publish a stage reading when it changes, completes, or ages five seconds."""

        if not self._counter_initialized:
            try:
                self._completed_units = _read_owned_work_units(
                    self._session_factory, run_id=self._run_id, lease_token=self._lease_token
                )
            except RunLeaseLost:
                raise
            except Exception:  # noqa: BLE001 - retry telemetry acquisition at the next callback
                logger.warning(
                    "materialization %s: progress baseline read failed", self._run_id, exc_info=True
                )
                return
            self._counter_initialized = True
        now = self._clock()
        stage_changed = stage != self._stage
        if stage_changed:
            if self._stage is not None:
                self._phase_seconds[self._stage] = self._phase_seconds.get(self._stage, 0) + max(
                    0, now - self._stage_clock
                )
            self._stage_clock = now
            self._completed_units += self._stage_units
            self._stage_units = 0
            self._stage = stage
            self._stage_started_at = utcnow()
        if rows_processed is not None:
            self._stage_units = max(self._stage_units, int(rows_processed))
        stage_complete = (
            rows_processed is not None and rows_total is not None and rows_processed >= rows_total
        )
        if (
            not stage_changed
            and not stage_complete
            and self._last_published_at is not None
            and now - self._last_published_at < _PROGRESS_PUBLISH_INTERVAL_SECONDS
        ):
            return
        record_progress(
            self._session_factory,
            run_id=self._run_id,
            lease_token=self._lease_token,
            # Preserve the existing API/UI activity label for nested entity COPY.
            stage="persisting_entities" if stage == "persisting_entity_values" else stage,
            # Only the batch writer reports committed source rows. All other
            # callbacks count stage-local entities, claims, pages, or steps.
            rows_processed=rows_processed if stage == "persisting_entities" else None,
            rows_total=(rows_total if stage in {"preparing_rows", "persisting_entities"} else None),
            work_units_done=self.work_units_done,
            phase_progress={
                "stage": stage,
                "completed": rows_processed,
                "total": rows_total,
                "observed_at": utcnow().replace(tzinfo=timezone.utc).isoformat(),
                "attempt_steps_seconds": {
                    **self._phase_seconds,
                    stage: self._phase_seconds.get(stage, 0) + max(0, now - self._stage_clock),
                },
            },
            active_stage_started_at=self._stage_started_at if stage_changed else None,
        )
        self._last_published_at = now


def _read_owned_work_units(
    session_factory: Callable[[], Any], *, run_id: uuid.UUID, lease_token: uuid.UUID
) -> int:
    """Seed this attempt from durable work through the same dedicated progress pool."""
    run = TabularOntologyMaterializationRun
    with session_factory() as side:
        done = side.exec(
            select(col(run.work_units_done))
            .where(
                col(run.id) == run_id,
                col(run.lease_token) == lease_token,
                col(run.status).in_(MATERIALIZATION_RUN_KIND.statuses.claimed),
            )
            .execution_options(include_all_project_branches=True)
        ).first()
    if done is None:
        raise RunLeaseLost(f"materialization run {run_id} lease was superseded")
    return int(done)


def check_cancellation(session_factory: Callable[[], Any], *, run_id: uuid.UUID) -> None:
    """Raise when an operator requested cancellation before expensive work starts."""

    try:
        with session_factory() as side:
            requested_at = side.exec(
                select(col(TabularOntologyMaterializationRun.cancel_requested_at)).where(
                    col(TabularOntologyMaterializationRun.id) == run_id
                )
            ).first()
    except Exception:  # noqa: BLE001 - a failed probe must not fail the run
        logger.warning(
            "materialization %s: cancellation probe failed; the run keeps going",
            run_id,
            exc_info=True,
        )
        return
    if requested_at is not None:
        raise MaterializationCancelled(f"materialization {run_id} was cancelled by an operator")


def record_progress(
    session_factory: Callable[[], Any],
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    stage: str | None = None,
    rows_processed: int | None = None,
    rows_total: int | None = None,
    work_units_done: int | None = None,
    active_stage_started_at: datetime | None = None,
    phase_progress: dict[str, Any] | None = None,
) -> None:
    """Write progress and probe cancellation in one short side transaction."""

    values: dict[str, Any] = {}
    if phase_progress is not None:
        values["phase_progress"] = phase_progress
    if rows_processed is not None:
        # A resumed writer starts its local counter at zero; never erase
        # source rows already committed by an earlier attempt.
        values["rows_processed"] = func.greatest(
            col(TabularOntologyMaterializationRun.rows_processed), rows_processed
        )
    if rows_total is not None:
        values["rows_total"] = rows_total
    values["active_stage_heartbeat_at"] = utcnow()
    if active_stage_started_at is not None:
        values["active_stage_started_at"] = active_stage_started_at
    try:
        report_progress(
            MATERIALIZATION_RUN_KIND,
            run_id,
            lease_token=lease_token,
            done=work_units_done,
            stage=stage,
            values=values,
            session_factory=session_factory,
            cancel_requested_field="cancel_requested_at",
        )
    except RunCancellationRequested as exc:
        raise MaterializationCancelled(str(exc)) from exc
    except RunLeaseLost:
        raise
    except Exception:  # noqa: BLE001 - telemetry must never fail the run
        logger.warning("materialization %s: progress write failed", run_id, exc_info=True)


__all__ = [
    "MaterializationCancelled",
    "MaterializationProgress",
    "check_cancellation",
    "record_progress",
]
