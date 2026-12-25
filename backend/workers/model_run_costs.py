"""Delayed Azure-billed cost reconciliation for model runs."""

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
from backend.models.modeling.lifecycle import ModelRun
from backend.models.modeling.telemetry import ModelRunTelemetrySample
from backend.modules.modeling.azure_cost import AzureCostClient, shared_cost_client
from backend.modules.modeling.cost_reconciliation import (
    STATE_KEY,
    CostRetryPolicy,
    CostTarget,
    reconcile_once,
)

logger = logging.getLogger(__name__)


def _parse_run_id(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except (TypeError, ValueError):
        logger.warning("Rejected model cost worker message with invalid run id %r", value)
        return None


def _with_model_run_branch(function: Any) -> Any:
    """Discover the immutable run checkout before cost reconciliation writes."""

    @wraps(function)
    def scoped(run_id: str, claim_token: str | None = None) -> None:
        parsed = _parse_run_id(run_id)
        if parsed is None:
            return
        with runtime.get_session() as session:
            branch_id = session.exec(
                select(ModelRun.project_branch_id)
                .where(ModelRun.id == parsed)
                .execution_options(include_all_project_branches=True)
            ).one_or_none()
        with selected_branch_scope(branch_id):
            function(run_id, claim_token)

    return scoped


def _cost_client() -> AzureCostClient:
    return shared_cost_client(
        settings.model_azure_subscription_id,
        settings.model_azure_resource_group,
        settings.model_azure_cost_api_version,
    )


def _run_state(run: ModelRun) -> dict[str, Any]:
    state = run.provider_state.get(STATE_KEY) if isinstance(run.provider_state, dict) else None
    return {
        **(state if isinstance(state, dict) else {}),
        "attempts": run.cost_reconciliation_attempts,
    }


def _set_run_state(run: ModelRun, state: dict[str, Any]) -> None:
    stored = {key: value for key, value in state.items() if key != "attempts"}
    run.cost_reconciliation_attempts = int(state.get("attempts") or 0)
    run.provider_state = {**(run.provider_state or {}), STATE_KEY: stored}


def _query_run(run: ModelRun, now: datetime) -> int | None:
    return _cost_client().query_run_cost(run_id=str(run.id), start=run.admitted_at, end=now)


def _apply_run_billed(session: Any, run: ModelRun, billed_cost: int, now: datetime) -> None:
    run.actual_cost_microusd = billed_cost
    run.cost_reconciled_at = now
    session.add(
        ModelRunTelemetrySample(
            tenant_id=run.tenant_id,
            run_id=run.id,
            project_branch_id=run.project_branch_id,
            provider_sample_id=f"billing:{run.cost_reconciliation_attempts}",
            observed_at=now,
            provider_status="Billed",
            instance_count=0,
            billed_cost_microusd=billed_cost,
            metrics={"source": "Azure Cost Management PreTaxCost"},
        )
    )


RUN_COST_TARGET = CostTarget(
    label="model run",
    model=ModelRun,
    anchor=lambda run: run.completed_at,
    get_state=_run_state,
    set_state=_set_run_state,
    query=_query_run,
    apply_billed=_apply_run_billed,
    record_failure=lambda _session, _run, _exc: None,
)


@dramatiq.actor(queue_name="modeling", max_retries=0, time_limit=120_000)
@_with_model_run_branch
def reconcile_model_run_cost(run_id: str, claim_token: str | None = None) -> None:
    """Reconcile delayed Azure-billed cost without relabeling rate-card estimates.

    Only the recovery sweep dispatches this actor, with the claim token it
    recorded on the run; a delivery without the current token returns without
    querying (see ``backend.modules.modeling.cost_reconciliation``).
    """

    parsed = _parse_run_id(run_id)
    if parsed is None:
        return
    reconcile_once(
        RUN_COST_TARGET,
        parsed,
        claim_token,
        session_factory=runtime.get_session,
        policy=CostRetryPolicy.from_settings(settings),
        now=utcnow,
    )


def enqueue_model_run_cost_reconciliation(run_id: uuid.UUID, claim_token: str) -> None:
    reconcile_model_run_cost.send(str(run_id), claim_token)


__all__ = ["RUN_COST_TARGET", "enqueue_model_run_cost_reconciliation", "reconcile_model_run_cost"]
