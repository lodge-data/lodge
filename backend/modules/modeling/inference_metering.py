"""Meter Lodge-hosted model inference per tenant as compute.

Every governed inference request (the M2 encoder, the M3 reranker, any model a
tenant deploys on Lodge serving) reserves its worst case of ``compute_ms``
when it is admitted and settles its measured share of the serving replica
when it ends (``backend.modules.metering.compute_units``). The reservation is
the request's own: a read-only tenant, or one at a hard compute allowance, is
refused before any GPU time is spent, and settled usage counts toward the
invoice and the spend cap like any other compute.

Reservations live in a control session committed before the request runs. A
request that never reaches a terminal state, or whose admission transaction
rolled back, is settled by ``settle_stranded_inference``.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, col, select

from backend.core.db.session import get_control_session
from backend.models.modeling.serving import ModelInferenceRequest, ModelServingProfile
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.admission import settle_many
from backend.modules.metering.compute_reservation import ComputeRefused, reserve_compute
from backend.modules.metering.compute_units import inference_compute_ms
from backend.modules.metering.resources import scoped_operation_ids
from backend.modules.modeling.errors import ModelInferenceError

logger = logging.getLogger(__name__)

INFERENCE_KIND = "inference"
#: A request still unsettled this long after its own timeout cannot be running.
STRANDED_AFTER = timedelta(hours=1)
_TERMINAL = frozenset({"succeeded", "failed"})
#: The longest request timeout a serving profile allows.
_MAX_TIMEOUT = timedelta(seconds=300)
_BATCH = 500


def reserve_inference_compute(request: ModelInferenceRequest, profile: ModelServingProfile) -> None:
    """Reserve the request's worst-case compute for its tenant, or refuse it."""
    try:
        reserve_compute(
            tenant_id=request.tenant_id,
            project_id=request.project_id,
            compute_ms=inference_compute_ms(profile, profile.request_timeout_seconds * 1000),
            operation_id=request.id,
            kind=INFERENCE_KIND,
            details={"inference_request_id": str(request.id)},
        )
    except ComputeRefused as exc:
        raise ModelInferenceError(exc.code, exc.message, status_code=exc.status_code) from exc


def _measured_ms(profile: ModelServingProfile | None, latency_ms: int | None) -> int:
    """The request's share of its replica, or 0 when it never measured a latency."""
    if profile is None or latency_ms is None:
        return 0
    return inference_compute_ms(profile, latency_ms)


def _unsettled(session: Session, request_id: uuid.UUID) -> list[UsageAdmission]:
    """The request's open reservations, found by their operation ids (indexed)."""
    request = session.get(ModelInferenceRequest, request_id)
    tenant_id = request.tenant_id if request is not None else None
    operation_ids = list(scoped_operation_ids(request_id, tenant_id).values())
    return list(
        session.exec(
            select(UsageAdmission).where(
                col(UsageAdmission.operation_id).in_(operation_ids),
                col(UsageAdmission.actual).is_(None),
            )
        ).all()
    )


def settle_inference_compute(
    request_id: uuid.UUID,
    profile: ModelServingProfile | None,
    latency_ms: int | None,
    *,
    failed: bool,
) -> None:
    """Settle a finished request's measured compute. Never raises into inference."""
    try:
        with get_control_session() as control:
            rows = _unsettled(control, request_id)
            if rows:
                actual = _measured_ms(profile, latency_ms)
                settle_many(
                    control, [(row.id, row.tenant_id, actual) for row in rows], failed=failed
                )
                control.commit()
    except Exception:
        # The reservation stays pending and the stranded sweep settles it.
        logger.exception("Inference compute settlement failed for %s", request_id)


def settle_stranded_inference(session: Session, *, now: datetime | None = None) -> int:
    """Settle reservations whose request ended, vanished, or outlived its timeout.

    A finished request settles its measured latency; one whose admission
    rolled back settles zero; one stuck past its timeout settles its
    reservation, the most it could have used. Returns how many were settled.
    """
    now = now or datetime.now(timezone.utc)
    pending = session.exec(
        select(UsageAdmission)
        .where(
            UsageAdmission.details["kind"].astext == INFERENCE_KIND,
            col(UsageAdmission.actual).is_(None),
            col(UsageAdmission.started_at) < now - timedelta(minutes=10),
        )
        .order_by(col(UsageAdmission.started_at))
        .limit(_BATCH)
    ).all()
    settled = 0
    for row in pending:
        request_id = uuid.UUID(row.details["inference_request_id"])
        request = session.get(ModelInferenceRequest, request_id)
        if request is not None and request.status in _TERMINAL:
            actual = _measured_ms(_profile(session, request), request.latency_ms)
        elif request is None and row.started_at < now - STRANDED_AFTER:
            actual = 0
        elif request is not None and row.started_at < now - STRANDED_AFTER - _MAX_TIMEOUT:
            actual = row.reserved
        else:
            continue
        failed = request is None or request.status != "succeeded"
        with session.begin_nested():
            settle_many(session, [(row.id, row.tenant_id, actual)], failed=failed)
        settled += 1
    if settled:
        logger.warning("Settled %d stranded inference compute reservations", settled)
    return settled


def _profile(session: Session, request: ModelInferenceRequest) -> ModelServingProfile | None:
    from backend.models.modeling.serving import ModelDeployment

    deployment = session.get(ModelDeployment, request.deployment_id)
    return (
        session.get(ModelServingProfile, deployment.serving_profile_id)
        if deployment is not None
        else None
    )
