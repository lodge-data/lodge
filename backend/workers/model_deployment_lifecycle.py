"""Claimed attempts and durable outcomes for the model deployment lifecycle lane.

Every write here goes through ``owned``: it happens only while the attempt
still holds the deployment's lifecycle token (see
``backend.modules.modeling.lifecycle_lanes``), and it releases the deployment
with the time the recovery sweep should dispatch it next.
"""

from __future__ import annotations

import logging
import uuid

from sqlmodel import Session

import backend.workers.runtime as runtime
from backend.config import settings
from backend.models.base import utcnow
from backend.models.modeling.serving import ModelDeployment
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.modeling.claim_lane import (
    backoff_seconds,
    commit_and_send,
    is_auth_rejection,
    owned,
    release,
)
from backend.modules.modeling.deployment_telemetry import record_deployment_telemetry
from backend.modules.modeling.lifecycle_lanes import DEPLOYMENT_LIFECYCLE_LANE, schedule_successor
from backend.modules.modeling.metrics import MODEL_DEPLOYMENT_TRANSITIONS

logger = logging.getLogger(__name__)

TERMINAL_DEPLOYMENT_STATUSES = frozenset({"stopped", "failed"})


def mark_deployment_ready(session: Session, deployment: ModelDeployment) -> None:
    deployment.status, deployment.phase = "ready", "ready_scale_to_zero"
    deployment.provisioned_at = deployment.provisioned_at or utcnow()
    MODEL_DEPLOYMENT_TRANSITIONS.labels(state="ready").inc()
    release(DEPLOYMENT_LIFECYCLE_LANE, deployment, None)
    publish_and_persist(
        session,
        build_domain_event(
            "model.deployment.ready",
            actor_id=deployment.requested_by,
            asset_kind="model",
            asset_id=deployment.model_id,
            project_id=deployment.project_id,
            tenant_id=deployment.tenant_id,
            payload={
                "deployment_id": str(deployment.id),
                "model_version_id": str(deployment.model_version_id),
                "min_replicas": deployment.min_replicas,
                "max_replicas": deployment.max_replicas,
            },
        ),
    )


def commit_deployment(session: Session) -> None:
    """Commit, then enqueue any successor this transaction handed the deployment to."""

    from backend.workers import model_deployments as dispatcher

    commit_and_send(
        session,
        lambda successor: dispatcher.send_model_deployment_message(
            successor.row_id,
            successor.status,
            successor.token,
            delay_seconds=successor.delay_seconds,
        ),
    )


def _backoff(failures: int, exc: BaseException | None) -> int:
    return backoff_seconds(
        failures,
        getattr(exc, "retry_after_seconds", None),
        base_seconds=settings.model_serving_poll_interval_seconds,
        cap_seconds=settings.model_azure_reconcile_max_backoff_seconds,
    )


def _fail_into_cleanup(
    session: Session, deployment: ModelDeployment, code: str, exc: BaseException
) -> None:
    """Fail a provisioning deployment and hand it to the stop lane to remove Azure resources."""

    deployment.status = "stopping"
    MODEL_DEPLOYMENT_TRANSITIONS.labels(state="failed_cleanup").inc()
    deployment.phase = "cleanup_after_failure"
    deployment.terminal_error_code = code
    deployment.terminal_error_message = str(exc)
    deployment.cancel_requested_at = deployment.cancel_requested_at or utcnow()
    deployment.progress = {
        **deployment.progress,
        "message": "Deployment failed; removing any Azure resources",
    }
    schedule_successor(session, DEPLOYMENT_LIFECYCLE_LANE, deployment, 0)
    session.add(deployment)
    record_deployment_telemetry(
        session,
        deployment=deployment,
        provider_status="Failed",
        metrics={"error_code": code, "error": str(exc)},
    )
    publish_and_persist(
        session,
        build_domain_event(
            "model.deployment.failed",
            actor_id=deployment.requested_by,
            asset_kind="model",
            asset_id=deployment.model_id,
            project_id=deployment.project_id,
            tenant_id=deployment.tenant_id,
            payload={"deployment_id": str(deployment.id), "error_code": code},
        ),
    )


def schedule_failed_cleanup(
    deployment_id: uuid.UUID, token: str, code: str, exc: BaseException
) -> None:
    with runtime.get_session() as session:
        deployment = owned(session, DEPLOYMENT_LIFECYCLE_LANE, deployment_id, token)
        if deployment is None or deployment.status in TERMINAL_DEPLOYMENT_STATUSES:
            return
        _fail_into_cleanup(session, deployment, code, exc)
        commit_deployment(session)


def retry_reconciliation(deployment_id: uuid.UUID, token: str, exc: BaseException) -> None:
    """Back off after a failed Azure status check, or fail the deployment into cleanup.

    Azure refusing the caller's identity, or
    ``model_serving_reconcile_max_failures`` consecutive failures, fails the
    deployment and removes its Azure resources.
    """

    with runtime.get_session() as session:
        deployment = owned(session, DEPLOYMENT_LIFECYCLE_LANE, deployment_id, token)
        if deployment is None or deployment.status in TERMINAL_DEPLOYMENT_STATUSES:
            return
        failures = int(deployment.progress.get("reconcile_failures") or 0) + 1
        deployment.progress = {
            **deployment.progress,
            "message": "Azure state check failed; retrying",
            "reconcile_failures": failures,
            "reconcile_error": str(exc),
        }
        if is_auth_rejection(exc) or failures >= settings.model_serving_reconcile_max_failures:
            _fail_into_cleanup(
                session, deployment, "azure_container_app_reconciliation_failed", exc
            )
        else:
            schedule_successor(
                session, DEPLOYMENT_LIFECYCLE_LANE, deployment, _backoff(failures, exc)
            )
            session.add(deployment)
        commit_deployment(session)


def retry_stop(deployment_id: uuid.UUID, token: str, error: BaseException | None) -> None:
    """Poll a deletion again after it failed or Azure still reports the app.

    ``error`` is None when the delete was accepted but the app still exists.
    Azure refusing the caller's identity, or
    ``model_serving_stop_max_failures`` consecutive unfinished deletions, ends
    the deployment ``failed`` with the error recorded, because the Container
    App may still exist and an operator must remove it.
    """

    with runtime.get_session() as session:
        deployment = owned(session, DEPLOYMENT_LIFECYCLE_LANE, deployment_id, token)
        if deployment is None or deployment.status in TERMINAL_DEPLOYMENT_STATUSES:
            return
        failures = int(deployment.progress.get("stop_failures") or 0) + 1
        detail = str(error) if error is not None else "Azure still reports the Container App"
        give_up = (error is not None and is_auth_rejection(error)) or (
            failures >= settings.model_serving_stop_max_failures
        )
        if give_up:
            deployment.status = "failed"
            deployment.phase = "stop_failed"
            deployment.terminal_error_code = "azure_container_app_stop_failed"
            deployment.terminal_error_message = (
                f"Azure resource removal did not finish after {failures} attempts; "
                f"the Container App may still exist: {detail}"
            )
            message = "Azure resource removal failed; remove the Container App manually"
            MODEL_DEPLOYMENT_TRANSITIONS.labels(state="stop_failed").inc()
            release(DEPLOYMENT_LIFECYCLE_LANE, deployment, None)
            logger.error("Model deployment %s could not be removed: %s", deployment_id, detail)
        else:
            if error is not None:
                deployment.phase = "delete_retry_pending"
                deployment.terminal_error_code = (
                    deployment.terminal_error_code or "azure_container_app_stop_failed"
                )
                deployment.terminal_error_message = detail
            message = "Azure resource removal pending; retrying"
            schedule_successor(
                session, DEPLOYMENT_LIFECYCLE_LANE, deployment, _backoff(failures, error)
            )
        deployment.progress = {
            **deployment.progress,
            "message": message,
            "stop_failures": failures,
            "stop_error": detail,
        }
        session.add(deployment)
        commit_deployment(session)


__all__ = [
    "commit_deployment",
    "TERMINAL_DEPLOYMENT_STATUSES",
    "retry_reconciliation",
    "retry_stop",
    "schedule_failed_cleanup",
]
