"""Estimated start times for queued materializations.

A builder whose load is queued wants to know whether to wait or come back
later. Each project branch's slots are replayed forward with the same slot
rule admission uses (``project_slots``): the runs executing now hold their
slots for their estimated remaining time, and the queued runs take the
earliest slot they may use, oldest first. Admission counts live runs per
branch, so the replay does too.

Durations come from the project's own recent finished runs: the median of its
small runs is the floor every run pays, and its large runs give a rows-per-
second rate. A project with no history uses its tenant's other recent runs;
nothing is read across tenants. Cache repairs only copy finished outputs, and
a run that kept an unchanged load's results did no load at all, so both are
left out of the history. The estimate ignores waits it cannot
predict (a purge, a linked mapping, another tenant's turn, a worker starting),
so it is a lower bound shown as "about", never a promise. With no finished
run to learn from there is no estimate.
"""

from __future__ import annotations

import heapq
import statistics
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from sqlalchemy import not_
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.core.runtime.fair_turns import utc
from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import (
    MATERIALIZATION_RUN_STATUSES,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_schemas import UNCHANGED_INPUT_OF_OPTION
from backend.modules.ontology.tabular_mapping.materialization.cache_repair import (
    CACHE_REPAIR_PARENT,
)
from backend.modules.ontology.tabular_mapping.project_slots import (
    is_small_run,
    project_admission_concurrency,
    small_lane_enabled,
    small_run_lanes,
    small_run_rows,
)
from backend.modules.ontology.tabular_mapping.purge_admission import same_tenant
from backend.modules.ontology.tabular_mapping.writer_admission import BLOCKED_PROJECT_ADMISSION

#: Finished runs read for a project, and for its tenant when the project has none.
_PROJECT_HISTORY = 50
_TENANT_HISTORY = 200
_FINISHED = ("completed", "completed_with_errors")
#: A queued run not yet refused, or refused only because the slots were full.
_SLOT_WAITS = (None, BLOCKED_PROJECT_ADMISSION)

_Run = TabularOntologyMaterializationRun
#: A project branch: the scope admission counts live runs in.
_Scope = tuple[uuid.UUID, uuid.UUID | None]


@dataclass(frozen=True)
class _DurationModel:
    """Seconds a run of a given size is expected to take."""

    floor_seconds: float
    rows_per_second: float | None

    def seconds(self, rows_total: int) -> float:
        if self.rows_per_second is None or self.rows_per_second <= 0:
            return self.floor_seconds
        return max(self.floor_seconds, rows_total / self.rows_per_second)


def estimated_wait_seconds(session: Session, runs: Iterable[_Run]) -> dict[uuid.UUID, int]:
    """Seconds until each queued run among ``runs`` is expected to start.

    Only a run waiting for a slot gets an entry. One waiting for a purge, a
    linked mapping, its own table or its tenant's share of workers waits for
    something the replay cannot time, and "starts in under a minute" beside
    an hour-long purge would mislead. Neither does a run get one when no
    finished run exists to estimate from.
    """

    wanted = [
        run
        for run in runs
        if run.status in MATERIALIZATION_RUN_STATUSES.queued
        and run.cancel_requested_at is None
        and run.blocked_reason in _SLOT_WAITS
    ]
    if not wanted:
        return {}
    now = utcnow()
    project_models: dict[uuid.UUID, _DurationModel | None] = {}
    tenant_models: dict[uuid.UUID | None, _DurationModel | None] = {}
    waits: dict[uuid.UUID, int] = {}
    for scope in {(run.project_id, run.project_branch_id) for run in wanted}:
        sample = next(run for run in wanted if (run.project_id, run.project_branch_id) == scope)
        model = _model_for(session, sample, project_models, tenant_models)
        if model is None:
            continue
        starts = _branch_starts(session, scope, model, now)
        for run in wanted:
            if (run.project_id, run.project_branch_id) == scope and run.id in starts:
                waits[run.id] = starts[run.id]
    return waits


def _model_for(
    session: Session,
    run: _Run,
    project_models: dict[uuid.UUID, _DurationModel | None],
    tenant_models: dict[uuid.UUID | None, _DurationModel | None],
) -> _DurationModel | None:
    if run.project_id not in project_models:
        project_models[run.project_id] = _duration_model(
            _history(session, run.tenant_id, run.project_id, _PROJECT_HISTORY)
        )
    model = project_models[run.project_id]
    if model is not None:
        return model
    if run.tenant_id not in tenant_models:
        tenant_models[run.tenant_id] = _duration_model(
            _history(session, run.tenant_id, None, _TENANT_HISTORY)
        )
    return tenant_models[run.tenant_id]


def _history(
    session: Session, tenant_id: uuid.UUID | None, project_id: uuid.UUID | None, limit: int
) -> list[tuple[int, float]]:
    """``(rows_total, seconds)`` of the tenant's recent finished runs, newest first."""

    statement = (
        select(_Run.rows_total, _Run.first_claimed_at, _Run.completed_at)
        .where(
            same_tenant(col(_Run.tenant_id), tenant_id),
            col(_Run.status).in_(_FINISHED),
            col(_Run.first_claimed_at).is_not(None),
            col(_Run.completed_at).is_not(None),
            not_(cast(Any, _Run.execution_options).has_key(CACHE_REPAIR_PARENT)),
            not_(cast(Any, _Run.execution_options).has_key(UNCHANGED_INPUT_OF_OPTION)),
        )
        .order_by(col(_Run.completed_at).desc())
        .limit(limit)
        # Run times, not content: a branch's loads take as long as main's.
        .execution_options(include_all_project_branches=True)
    )
    if project_id is not None:
        statement = statement.where(_Run.project_id == project_id)
    history: list[tuple[int, float]] = []
    for rows_total, claimed_at, completed_at in session.exec(statement).all():
        seconds = (utc(completed_at) - utc(claimed_at)).total_seconds()
        if seconds >= 0:
            history.append((int(rows_total or 0), seconds))
    return history


def _duration_model(history: Sequence[tuple[int, float]]) -> _DurationModel | None:
    if not history:
        return None
    # Run time depends on size, whether or not small lanes are switched on.
    threshold = small_run_rows()
    small = [seconds for rows, seconds in history if rows <= threshold]
    large = [(rows, seconds) for rows, seconds in history if rows > threshold]
    floor = statistics.median(small) if small else statistics.median(s for _r, s in history)
    large_seconds = sum(seconds for _rows, seconds in large)
    rate = sum(rows for rows, _s in large) / large_seconds if large_seconds > 0 else None
    return _DurationModel(floor_seconds=floor, rows_per_second=rate)


def _branch_starts(
    session: Session, scope: _Scope, model: _DurationModel, now: datetime
) -> dict[uuid.UUID, int]:
    """Replay one project branch's slots forward; each queued run's start in seconds."""

    project_id, branch_id = scope
    branch = owned_by_clause(_Run, branch_id)
    rows = session.execute(
        sa_select(
            col(_Run.id),
            col(_Run.status),
            col(_Run.rows_total),
            col(_Run.first_claimed_at),
            col(_Run.started_at),
        )
        .where(
            col(_Run.project_id) == project_id,
            branch,
            col(_Run.cancel_requested_at).is_(None),
            col(_Run.status).in_(
                (*MATERIALIZATION_RUN_STATUSES.queued, *MATERIALIZATION_RUN_STATUSES.claimed)
            ),
        )
        .order_by(col(_Run.created_at), col(_Run.id))
        # The branch is bound explicitly above, whatever the request's scope.
        .execution_options(include_all_project_branches=True)
    ).all()
    # Each slot is the time it frees up, in seconds from now.
    regular = [0.0] * project_admission_concurrency()
    lanes = [0.0] * (small_run_lanes() if small_lane_enabled() else 0)
    queued: list[Any] = []
    lanes_held = 0
    for run_id, status, rows_total, first_claimed_at, started_at in rows:
        if status in MATERIALIZATION_RUN_STATUSES.queued:
            queued.append((run_id, int(rows_total or 0)))
            continue
        started = first_claimed_at or started_at or now
        elapsed = max(0.0, (utc(now) - utc(started)).total_seconds())
        remaining = max(0.0, model.seconds(int(rows_total or 0)) - elapsed)
        # As admission counts: small runs fill the lanes first, the rest
        # hold regular slots.
        if is_small_run(int(rows_total or 0)) and lanes_held < len(lanes):
            lanes[lanes_held] = remaining
            lanes_held += 1
        else:
            _hold(regular, remaining)
    heapq.heapify(regular)
    heapq.heapify(lanes)
    starts: dict[uuid.UUID, int] = {}
    for run_id, rows_total in queued:
        duration = model.seconds(rows_total)
        if is_small_run(rows_total) and lanes and lanes[0] < regular[0]:
            slots = lanes
        else:
            slots = regular
        start = heapq.heappop(slots)
        heapq.heappush(slots, start + duration)
        starts[run_id] = round(start)
    return starts


def _hold(slots: list[float], seconds: float) -> None:
    """Hold the earliest-free slot for ``seconds`` more (a live run's remainder).

    More live runs than slots happens after the concurrency is lowered; the
    extra runs stack on the slots they will free last.
    """

    index = min(range(len(slots)), key=slots.__getitem__)
    slots[index] += seconds


__all__ = ["estimated_wait_seconds"]
