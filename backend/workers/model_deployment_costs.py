"""Delayed Azure-billed cost reconciliation for live model deployments."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from functools import wraps
from typing import Any

import dramatiq
from sqlmodel import select

import backend.workers.runtime as runtime
from backend.config import settings
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.modeling.serving import ModelDeployment
from backend.modules.modeling.azure_cost import AzureCostClient, shared_cost_client
from backend.modules.modeling.cost_reconciliation import (
    STATE_KEY,
    CostRetryPolicy,
    CostTarget,
    reconcile_once,
)
from backend.modules.modeling.deployment_telemetry import record_deployment_telemetry

logger = logging.getLogger(__name__)


def _parse_deployment_id(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except (TypeError, ValueError):
        logger.warning("Rejected model deployment cost message with invalid id %r", value)
        return None


def _with_model_deployment_branch(function: Any) -> Any:
    """Discover the deployment checkout before cost reconciliation writes."""

    @wraps(function)
    def scoped(deployment_id: str, claim_token: str | None = None) -> None:
        parsed = _parse_deployment_id(deployment_id)
        if parsed is None:
            return
        with runtime.get_session() as session:
            branch_id = session.exec(
                select(ModelDeployment.project_branch_id)
                .where(ModelDeployment.id == parsed)
                .execution_options(include_all_project_branches=True)
            ).one_or_none()
        with selected_branch_scope(branch_id):
            function(deployment_id, claim_token)

    return scoped


def _cost_client() -> AzureCostClient:
    return shared_cost_client(
        settings.model_azure_subscription_id,
        settings.model_azure_resource_group,
        settings.model_azure_cost_api_version,
    )


def _deployment_state(deployment: ModelDeployment) -> dict[str, Any]:
    progress = deployment.progress if isinstance(deployment.progress, dict) else {}
    state = progress.get(STATE_KEY)
    return dict(state) if isinstance(state, dict) else {}


def _set_deployment_state(deployment: ModelDeployment, state: dict[str, Any]) -> None:
    deployment.progress = {**(deployment.progress or {}), STATE_KEY: state}


def _query_deployment(deployment: ModelDeployment, now: datetime) -> int | None:
    return _cost_client().query_tagged_cost(
        tag_name="lodge_deployment_id",
        tag_value=str(deployment.id),
        start=deployment.created_at,
        end=now,
        operation="query tagged model deployment cost",
    )


def _apply_deployment_billed(
    session: Any, deployment: ModelDeployment, billed_cost: int, _now: datetime
) -> None:
    deployment.actual_cost_microusd = billed_cost
    record_deployment_telemetry(
        session,
        deployment=deployment,
        provider_status="Billed",
        billed_cost_microusd=billed_cost,
        metrics={"source": "Azure Cost Management PreTaxCost"},
    )


def _record_deployment_failure(
    session: Any, deployment: ModelDeployment, exc: BaseException
) -> None:
    record_deployment_telemetry(
        session,
        deployment=deployment,
        provider_status="BillingError",
        metrics={"error": str(exc)},
    )


DEPLOYMENT_COST_TARGET = CostTarget(
    label="model deployment",
    model=ModelDeployment,
    anchor=lambda deployment: deployment.stopped_at,
    get_state=_deployment_state,
    set_state=_set_deployment_state,
    query=_query_deployment,
    apply_billed=_apply_deployment_billed,
    record_failure=_record_deployment_failure,
)


# time_limit sizing is LOAD-BEARING for the whole fleet, not just this actor.
# The workers run one process with two threads and a 2-connection DB pool;
# while a large materialization holds those connections through a multi-minute
# drain, a cost invocation queues on the pool inside uninterruptible C code.
# At the old 120s limit dramatiq's interrupt could not land there, and its
# escalation KILLS THE WORKER PROCESS - taking the in-flight materialization
# attempt down with it. The HTTP call itself is bounded by
# the client's own 30s timeout; the generous limit only covers pool waits.
@dramatiq.actor(queue_name="modeling", max_retries=0, time_limit=1_800_000)
@_with_model_deployment_branch
def reconcile_model_deployment_cost(deployment_id: str, claim_token: str | None = None) -> None:
    """Reconcile aggregate billed cost without inventing per-request allocation.

    Only the recovery sweep dispatches this actor, with the claim token it
    recorded on the deployment; a delivery without the current token returns
    without querying (see ``backend.modules.modeling.cost_reconciliation``).
    """

    parsed = _parse_deployment_id(deployment_id)
    if parsed is None:
        return
    reconcile_once(
        DEPLOYMENT_COST_TARGET,
        parsed,
        claim_token,
        session_factory=runtime.get_session,
        policy=CostRetryPolicy.from_settings(settings),
        now=utcnow,
    )


def enqueue_model_deployment_cost_reconciliation(
    deployment_id: uuid.UUID, claim_token: str
) -> None:
    reconcile_model_deployment_cost.send(str(deployment_id), claim_token)


__all__ = [
    "DEPLOYMENT_COST_TARGET",
    "enqueue_model_deployment_cost_reconciliation",
    "reconcile_model_deployment_cost",
]
