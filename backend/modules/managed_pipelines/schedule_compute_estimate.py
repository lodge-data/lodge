"""Estimate a pipeline's monthly compute if its schedules were switched on.

Formula: the mean metered ``compute_ms`` of the definition's most recent
successful runs (vCPU-milliseconds: wall time times the slot's vCPUs, see
``backend/modules/metering/compute_units.py``), times the fires a month of its
enabled cron and interval triggers. A run's compute is the settled
``usage_admissions`` rows of the tenant that carry the run in
``details->>'pipeline_run_id'`` (``backend/modules/metering/
pipeline_run_attribution.py``). The price is the tenant's ``compute_ms``
overage price per vCPU-hour, when its resource policy has one.

Nothing is guessed: with no successful run there is no estimate, and a run
whose compute is not fully settled is left out of the mean.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from croniter import croniter  # type: ignore[import-untyped]
from sqlalchemy import Integer, cast, func
from sqlmodel import Session, col, select

from backend.models.pipelines.definitions import (
    ManagedPipelineDefinition,
    ManagedPipelineTrigger,
)
from backend.models.pipelines.enums import ManagedPipelineRunStatus, ManagedPipelineTriggerType
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.usage.admissions import UsageAdmission
from backend.modules.managed_pipelines.cron_schedule import cron_zone
from backend.modules.managed_pipelines.definitions.state import definition_triggers
from backend.modules.metering.pipeline_run_attribution import PIPELINE_RUN_KEY
from backend.modules.metering.policy import BILLING_UNITS
from backend.modules.metering.resources import policy_state

logger = logging.getLogger(__name__)

EstimateStatus = Literal["estimated", "not_run_yet", "not_measured", "no_schedule"]

#: Runs averaged into the per-run compute.
MEASURED_RUNS = 5
#: Successful runs searched for measured ones. Runs older than run attribution
#: have no attributed compute and are skipped.
CANDIDATE_RUNS = 20
#: Work a run enqueued may start shortly after the run records completion.
SETTLE_SLACK = timedelta(hours=1)
#: A Gregorian year over twelve, so monthly schedules average correctly.
AVERAGE_MONTH = timedelta(days=365.2425 / 12)
#: Cron fires are counted across one year, or until this many fires when the
#: schedule is frequent enough that a shorter window already measures its rate.
CRON_HORIZON = timedelta(days=365)
CRON_MAX_FIRES = 3_000

_MS_PER_VCPU_HOUR = BILLING_UNITS["compute_ms"][1]


@dataclass(frozen=True)
class ScheduleComputeEstimate:
    status: EstimateStatus
    runs_measured: int
    vcpu_hours_per_run: float | None
    scheduled_runs_per_month: float
    monthly_vcpu_hours: float | None
    usd_per_vcpu_hour: float | None
    monthly_usd: float | None


def estimate_schedule_compute(
    session: Session,
    definition: ManagedPipelineDefinition,
    *,
    now: datetime | None = None,
) -> ScheduleComputeEstimate:
    """Monthly vCPU-hours (and USD when priced) of this definition's schedules."""
    moment = now or datetime.now(timezone.utc)
    runs_per_month = scheduled_runs_per_month(
        definition_triggers(session, definition.id), now=moment
    )
    price = compute_overage_price(session, definition.tenant_id)
    runs = session.exec(
        select(ManagedPipelineRun)
        .where(
            ManagedPipelineRun.definition_id == definition.id,
            ManagedPipelineRun.status == ManagedPipelineRunStatus.SUCCEEDED.value,
            col(ManagedPipelineRun.completed_at).is_not(None),
        )
        .order_by(col(ManagedPipelineRun.completed_at).desc())
        .limit(CANDIDATE_RUNS)
    ).all()
    if not runs:
        return _no_estimate("not_run_yet", runs_per_month, price)
    per_run_ms = _measured_run_compute_ms(session, definition.tenant_id, list(runs))
    if not per_run_ms:
        return _no_estimate("not_measured", runs_per_month, price)
    vcpu_hours_per_run = sum(per_run_ms) / len(per_run_ms) / _MS_PER_VCPU_HOUR
    monthly = vcpu_hours_per_run * runs_per_month
    return ScheduleComputeEstimate(
        status="estimated" if runs_per_month > 0 else "no_schedule",
        runs_measured=len(per_run_ms),
        vcpu_hours_per_run=vcpu_hours_per_run,
        scheduled_runs_per_month=runs_per_month,
        monthly_vcpu_hours=monthly if runs_per_month > 0 else None,
        usd_per_vcpu_hour=price,
        monthly_usd=monthly * price if runs_per_month > 0 and price is not None else None,
    )


def _no_estimate(
    status: EstimateStatus, runs_per_month: float, price: float | None
) -> ScheduleComputeEstimate:
    return ScheduleComputeEstimate(
        status=status,
        runs_measured=0,
        vcpu_hours_per_run=None,
        scheduled_runs_per_month=runs_per_month,
        monthly_vcpu_hours=None,
        usd_per_vcpu_hour=price,
        monthly_usd=None,
    )


def _measured_run_compute_ms(
    session: Session, tenant_id: uuid.UUID | None, runs: list[ManagedPipelineRun]
) -> list[int]:
    """Settled compute of the newest fully measured runs, newest first."""
    run_key = col(UsageAdmission.details)[PIPELINE_RUN_KEY].astext
    earliest = min(run.created_at for run in runs)
    latest = max(run.completed_at for run in runs if run.completed_at is not None)
    rows = session.exec(
        select(
            run_key,
            func.coalesce(func.sum(UsageAdmission.actual), 0),
            func.count(),
            func.sum(cast(col(UsageAdmission.actual).is_(None), Integer)),
        )
        .where(
            # The tenant's own row only: admission also writes a deployment
            # row for every tenant operation, which would double the total.
            UsageAdmission.tenant_id == tenant_id,
            UsageAdmission.metric == "compute_ms",
            UsageAdmission.payer == "lodge",
            UsageAdmission.started_at >= earliest,
            UsageAdmission.started_at <= latest + SETTLE_SLACK,
            run_key.in_([str(run.id) for run in runs]),
        )
        .group_by(run_key)
    ).all()
    measured = {
        key: int(total or 0) for key, total, count, unsettled in rows if count and not unsettled
    }
    per_run = [measured[str(run.id)] for run in runs if str(run.id) in measured]
    return per_run[:MEASURED_RUNS]


def scheduled_runs_per_month(triggers: list[ManagedPipelineTrigger], *, now: datetime) -> float:
    """Fires in an average month of the enabled cron and interval triggers."""
    total = 0.0
    for trigger in triggers:
        if not trigger.enabled:
            continue
        config = trigger.config or {}
        if trigger.trigger_type == ManagedPipelineTriggerType.INTERVAL.value:
            total += _interval_runs_per_month(config.get("interval_minutes"))
        elif trigger.trigger_type == ManagedPipelineTriggerType.CRON.value:
            total += cron_runs_per_month(
                str(config.get("schedule") or "").strip(),
                str(config.get("timezone") or "").strip(),
                now=now,
            )
    return total


def _interval_runs_per_month(raw_minutes: object) -> float:
    try:
        minutes = int(raw_minutes)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return 0.0
    if minutes <= 0:
        return 0.0
    return AVERAGE_MONTH / timedelta(minutes=minutes)


def cron_runs_per_month(schedule: str, timezone_name: str, *, now: datetime) -> float:
    """Fires a month of a cron schedule, counted in its own zone (DST included).

    A schedule the scheduler cannot parse never fires, so it counts zero.
    """
    if not schedule:
        return 0.0
    base = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    try:
        return _count_cron_runs_per_month(schedule, timezone_name, base)
    except ValueError:
        # croniter's parse and impossible-date errors are ValueErrors.
        logger.warning("cron trigger schedule %r cannot be evaluated; it never fires", schedule)
        return 0.0


def _count_cron_runs_per_month(schedule: str, timezone_name: str, base: datetime) -> float:
    fires = croniter(schedule, base.astimezone(cron_zone(timezone_name)))
    horizon_end = base + CRON_HORIZON
    count = 0
    window = CRON_HORIZON
    while count < CRON_MAX_FIRES:
        fire = fires.get_next(datetime)
        if fire >= horizon_end:
            break
        count += 1
        if count == CRON_MAX_FIRES:
            window = fire - base
    return count * (AVERAGE_MONTH / window) if window > timedelta(0) else 0.0


def compute_overage_price(session: Session, tenant_id: uuid.UUID | None) -> float | None:
    """The tenant's compute price in USD per vCPU-hour, or None when unpriced."""
    if tenant_id is None:
        return None
    policy, _active = policy_state(session, tenant_id)
    if policy is None:
        return None
    for allowance in policy.allowances:
        if allowance.metric == "compute_ms" and allowance.overage_usd_per_unit is not None:
            return allowance.overage_usd_per_unit
    return None
