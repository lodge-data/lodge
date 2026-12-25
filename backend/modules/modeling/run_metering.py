"""Meter model runs on Lodge's Azure ML per tenant as compute.

A training, evaluation or prediction run on an Azure ML profile reserves its
admitted worst-case cost (``ModelRun.reserved_cost_microusd``) as
``compute_ms`` before the run row exists, converted at the configured unit rate
(``backend.modules.metering.compute_units.azure_cost_compute_ms``). A tenant
at a hard compute allowance, or a read-only one, is refused before any Azure
time is spent. When the run ends it settles what it cost: Azure's billed
amount when cost reconciliation already has it, otherwise the rate-card cost
the lifecycle accrued. Settled usage counts toward the invoice and the spend
cap like any other compute.

A self-hosted run uses the customer's own machine and is not metered.

Reservations live in a control session committed before the run is created
(``backend.modules.metering.compute_reservation``). ``settle_finished_model_runs``
(the hourly reservation sweep) settles each reservation once its run ends,
and settles zero for one whose admission rolled back and left no run.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, cast, or_
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session, col, select

from backend.models.modeling.lifecycle import ModelComputeProfile, ModelRun
from backend.models.modeling.lifecycle_enums import ModelComputeProvider, ModelRunStatus
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.admission import settle_many
from backend.modules.metering.compute_reservation import reserve_compute
from backend.modules.metering.compute_units import azure_cost_compute_ms

MODEL_RUN_KIND = "model_run"
#: A reservation with no run this long after admission rolled back with it.
ABANDONED_AFTER = timedelta(hours=1)
_TERMINAL = (
    ModelRunStatus.SUCCEEDED.value,
    ModelRunStatus.FAILED.value,
    ModelRunStatus.CANCELLED.value,
)
_BATCH = 500


def is_metered(profile: ModelComputeProfile) -> bool:
    return profile.provider == ModelComputeProvider.AZURE_ML_SERVERLESS.value


def reserve_model_run_compute(
    *,
    run_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    profile: ModelComputeProfile,
    reserved_cost_microusd: int,
) -> None:
    """Reserve the run's worst-case compute for its tenant, or raise ``ComputeRefused``."""
    if not is_metered(profile):
        return
    reserve_compute(
        tenant_id=tenant_id,
        project_id=project_id,
        compute_ms=azure_cost_compute_ms(reserved_cost_microusd),
        operation_id=run_id,
        kind=MODEL_RUN_KIND,
        details={"model_run_id": str(run_id)},
    )


def _final_cost(run: ModelRun) -> int:
    """Azure's billed cost when reconciled, otherwise the accrued rate-card cost."""
    if run.actual_cost_microusd is not None:
        return run.actual_cost_microusd
    return run.accrued_cost_microusd


def settle_finished_model_runs(session: Session, *, now: datetime | None = None) -> int:
    """Settle one batch of reservations whose run ended or never existed; returns the count.

    Only settleable reservations are selected, so runs still in progress never
    fill a batch ahead of finished ones.
    """
    now = now or datetime.now(timezone.utc)
    run_id = cast(UsageAdmission.details["model_run_id"].astext, PG_UUID(as_uuid=True))
    pending = session.exec(
        select(UsageAdmission, ModelRun)
        .outerjoin(ModelRun, col(ModelRun.id) == run_id)
        .where(
            UsageAdmission.details["kind"].astext == MODEL_RUN_KIND,
            col(UsageAdmission.actual).is_(None),
            or_(
                col(ModelRun.status).in_(_TERMINAL),
                and_(
                    col(ModelRun.id).is_(None),
                    col(UsageAdmission.started_at) < now - ABANDONED_AFTER,
                ),
            ),
        )
        .order_by(col(UsageAdmission.started_at))
        .limit(_BATCH)
    ).all()
    for row, run in pending:
        if run is None:
            actual, failed = 0, True
        else:
            actual = azure_cost_compute_ms(_final_cost(run))
            failed = run.status != ModelRunStatus.SUCCEEDED.value
        with session.begin_nested():
            settle_many(session, [(row.id, row.tenant_id, actual)], failed=failed)
    return len(pending)


__all__ = [
    "MODEL_RUN_KIND",
    "is_metered",
    "reserve_model_run_compute",
    "settle_finished_model_runs",
]
