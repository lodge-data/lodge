"""Append-only model deployment provider telemetry."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelDeploymentTelemetrySample,
)


def record_deployment_telemetry(
    session: Session,
    *,
    deployment: ModelDeployment,
    provider_status: str,
    metrics: dict[str, Any],
    billed_cost_microusd: int | None = None,
) -> None:
    """Persist one complete observation; callers own the surrounding transaction."""

    session.add(
        ModelDeploymentTelemetrySample(
            tenant_id=deployment.tenant_id,
            deployment_id=deployment.id,
            project_branch_id=deployment.project_branch_id,
            provider_sample_id=str(uuid.uuid4()),
            observed_at=utcnow(),
            provider_status=provider_status,
            billed_cost_microusd=billed_cost_microusd,
            metrics=metrics,
        )
    )


__all__ = ["record_deployment_telemetry"]
