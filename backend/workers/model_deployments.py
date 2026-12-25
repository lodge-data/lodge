"""Durable Azure model deployments use one lifecycle token per attempt.

A delivery without the current token never calls Azure. Each committed outcome
rotates its token and schedules one successor. Recovery redispatches lost
successors; API changes claim work immediately on creation or a stop request.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable

import dramatiq
from fastapi import HTTPException
from sqlmodel import Session

import backend.workers.runtime as runtime
from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.models.modeling.serving import ModelServingProfile
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.modeling.azure_container_apps import (
    AzureContainerAppsClient,
    AzureContainerAppsConfig,
    build_container_app_payload,
    container_app_state,
    probe_model_health,
)
from backend.modules.modeling.claim_lane import (
    begin_attempt,
    claim_row,
    owned,
    release,
)
from backend.modules.modeling.cost_reconciliation import first_attempt_at
from backend.modules.modeling.deployment_telemetry import record_deployment_telemetry
from backend.modules.modeling.lifecycle_lanes import (
    DEPLOYMENT_LIFECYCLE_LANE,
    DISPATCH_LEASE_SECONDS,
    execution_lease_seconds,
    schedule_successor,
)
from backend.modules.modeling.metrics import MODEL_DEPLOYMENT_TRANSITIONS
from backend.modules.modeling.serving_artifacts import publish_serving_bundle
from backend.modules.modeling.serving_intents import require_serving_intent
from backend.modules.modeling.serving_runtimes import runtime_for_model, runtime_for_profile
from backend.workers.model_deployment_lifecycle import (
    TERMINAL_DEPLOYMENT_STATUSES,
    commit_deployment,
    mark_deployment_ready,
    retry_reconciliation,
    retry_stop,
    schedule_failed_cleanup,
)
from backend.workers.model_deployment_scope import (
    deployment_branch_id,
    deployment_tenant_id,
)
from backend.workers.model_deployment_scope import (
    parse_deployment_id as _parse_deployment_id,
)
from backend.workers.model_deployment_scope import (
    with_model_deployment_branch as _with_model_deployment_branch,
)

logger = logging.getLogger(__name__)

_READY_PROVISIONING_STATES = {"Succeeded"}
_FAILED_PROVISIONING_STATES = {"Failed", "Canceled"}


def _client() -> AzureContainerAppsClient:
    return AzureContainerAppsClient(AzureContainerAppsConfig.from_settings(settings))


@dramatiq.actor(queue_name="modeling", max_retries=0, time_limit=3_600_000)
@_with_model_deployment_branch
def provision_model_deployment(deployment_id: str, claim_token: str | None = None) -> None:
    """Create one immutable scale-to-zero app and configure Easy Auth."""

    parsed = _parse_deployment_id(deployment_id)
    if parsed is None:
        return
    token = begin_attempt(
        runtime.get_session,
        DEPLOYMENT_LIFECYCLE_LANE,
        parsed,
        claim_token,
        lease_seconds=execution_lease_seconds(provision_model_deployment),
    )
    if token is None:
        return
    try:
        with runtime.get_session() as session:
            deployment = owned(session, DEPLOYMENT_LIFECYCLE_LANE, parsed, token)
            if deployment is None:
                return
            if deployment.status != "queued":
                schedule_successor(session, DEPLOYMENT_LIFECYCLE_LANE, deployment, 0)
                session.add(deployment)
                commit_deployment(session)
                return
            if deployment.cancel_requested_at is not None:
                deployment.status = "stopped"
                deployment.phase = "stopped_before_provisioning"
                deployment.progress = {"message": "Deployment stopped", "percent": 100}
                deployment.stopped_at = utcnow()
                deployment.actual_cost_microusd = 0
                deployment.cost_reconciliation_status = "not_incurred"
                MODEL_DEPLOYMENT_TRANSITIONS.labels(state="stopped_before_provisioning").inc()
                release(DEPLOYMENT_LIFECYCLE_LANE, deployment, None)
                session.add(deployment)
                commit_deployment(session)
                return
            profile = session.get(ModelServingProfile, deployment.serving_profile_id)
            if profile is None or not profile.enabled:
                raise RuntimeError("admitted serving profile is missing or disabled")
            model = session.get(ModelAsset, deployment.model_id)
            version = session.get(ModelVersion, deployment.model_version_id)
            if model is None or version is None:
                raise RuntimeError("admitted model or version is missing")
            require_serving_intent(session, deployment)
            model_runtime = runtime_for_model(model, version)
            profile_runtime = runtime_for_profile(profile.runtime_kind)
            if model_runtime != profile_runtime:
                raise RuntimeError("admitted serving profile no longer matches the model runtime")
            deployment.status = "provisioning"
            deployment.phase = "publishing_serving_artifacts"
            deployment.progress = {
                "message": "Publishing verified model artifacts",
                "percent": 10,
            }
            session.add(deployment)
            commit_deployment(session)

            app_name = deployment.provider_app_name
            location = deployment.region
            model_id = str(deployment.model_id)
            model_version_id = str(deployment.model_version_id)
            project_id = str(deployment.project_id)
            tenant_id = deployment.tenant_id
            if tenant_id is None:
                raise RuntimeError("admitted deployment has no tenant")
            manifest_key = deployment.serving_manifest_key
            manifest_sha256 = deployment.serving_manifest_sha256
            cpu_millicores = profile.cpu_millicores
            memory_mib = profile.memory_mib
            max_replicas = deployment.max_replicas
            concurrent_requests = profile.concurrent_requests
            max_request_rows = profile.max_request_rows
            max_request_bytes = profile.max_request_bytes
            workload_profile_name = profile.workload_profile_name
            startup_timeout_seconds = {
                "lodge_m2_encoder": 600,
                "lodge_m3_resolver": 1200,
                "lodge_m1_extractor": 1200,
            }.get(model_runtime.key, 300)

        manifest_url = publish_serving_bundle(
            tenant_id=tenant_id,
            manifest_key=manifest_key,
            manifest_sha256=manifest_sha256,
        )
        with runtime.get_session() as session:
            deployment = owned(session, DEPLOYMENT_LIFECYCLE_LANE, parsed, token)
            if deployment is None:
                return
            if deployment.status != "provisioning":
                schedule_successor(session, DEPLOYMENT_LIFECYCLE_LANE, deployment, 0)
                session.add(deployment)
                commit_deployment(session)
                return
            require_serving_intent(session, deployment)
            deployment.phase = "creating_container_app"
            deployment.progress = {"message": "Creating Azure Container App", "percent": 20}
            session.add(deployment)
            commit_deployment(session)

        config = AzureContainerAppsConfig.from_settings(settings).for_runtime(
            model_runtime, settings
        )
        client = AzureContainerAppsClient(config)
        payload = build_container_app_payload(
            config=config,
            location=location,
            app_name=app_name,
            deployment_id=str(parsed),
            model_id=model_id,
            model_version_id=model_version_id,
            project_id=project_id,
            manifest_url=manifest_url,
            manifest_sha256=manifest_sha256,
            cpu_millicores=cpu_millicores,
            memory_mib=memory_mib,
            max_replicas=max_replicas,
            concurrent_requests=concurrent_requests,
            max_request_rows=max_request_rows,
            max_request_bytes=max_request_bytes,
            workload_profile_name=workload_profile_name,
            startup_timeout_seconds=startup_timeout_seconds,
        )
        provider = client.create_app(app_name, payload)
        with runtime.get_session() as session:
            deployment = owned(session, DEPLOYMENT_LIFECYCLE_LANE, parsed, token)
            if deployment is None:
                return
            deployment.provider_resource_id = str(provider.get("id") or "") or None
            if deployment.status == "provisioning":
                deployment.phase = "waiting_for_provider_creation"
                deployment.progress = {
                    "message": "Azure accepted the Container App",
                    "percent": 25,
                }
                schedule_successor(
                    session,
                    DEPLOYMENT_LIFECYCLE_LANE,
                    deployment,
                    settings.model_serving_poll_interval_seconds,
                )
            else:
                # A stop arrived while the app was being created: the stop lane
                # now deletes the app this attempt created.
                schedule_successor(session, DEPLOYMENT_LIFECYCLE_LANE, deployment, 0)
            session.add(deployment)
            record_deployment_telemetry(
                session,
                deployment=deployment,
                provider_status="Created",
                metrics={"provider_state": provider},
            )
            commit_deployment(session)
    except HTTPException as exc:
        schedule_failed_cleanup(parsed, token, "model_content_unavailable", exc)
    except Exception as exc:
        logger.exception("Failed to provision model deployment %s", parsed)
        schedule_failed_cleanup(parsed, token, "azure_container_app_provisioning_failed", exc)


@dramatiq.actor(queue_name="modeling", max_retries=0, time_limit=120_000)
@_with_model_deployment_branch
def reconcile_model_deployment(deployment_id: str, claim_token: str | None = None) -> None:
    """Converge provisioning against observed Azure state."""

    parsed = _parse_deployment_id(deployment_id)
    if parsed is None:
        return
    token = begin_attempt(
        runtime.get_session,
        DEPLOYMENT_LIFECYCLE_LANE,
        parsed,
        claim_token,
        lease_seconds=execution_lease_seconds(reconcile_model_deployment),
    )
    if token is None:
        return
    try:
        with runtime.get_session() as session:
            deployment = owned(session, DEPLOYMENT_LIFECYCLE_LANE, parsed, token)
            if deployment is None:
                return
            if deployment.status != "provisioning" or deployment.cancel_requested_at is not None:
                if deployment.cancel_requested_at is not None:
                    deployment.status = "stopping"
                schedule_successor(session, DEPLOYMENT_LIFECYCLE_LANE, deployment, 0)
                session.add(deployment)
                commit_deployment(session)
                return
            app_name = deployment.provider_app_name
            phase = deployment.phase
            expected_model_version_id = str(deployment.model_version_id)
            profile = session.get(ModelServingProfile, deployment.serving_profile_id)
            if profile is None:
                raise RuntimeError("admitted serving profile is missing")
            require_serving_intent(session, deployment)
            expected_runtime = profile.runtime_kind

        client = _client()
        provider = client.get_app_or_none(app_name)
        if provider is None:
            raise RuntimeError(f"Azure Container App {app_name} does not exist")
        state, fqdn = container_app_state(provider)
        if state in _FAILED_PROVISIONING_STATES:
            raise RuntimeError(f"Azure Container App provisioning ended with {state}")
        with runtime.get_session() as session:
            deployment = owned(session, DEPLOYMENT_LIFECYCLE_LANE, parsed, token)
            if deployment is None:
                return
            require_serving_intent(session, deployment)
        if phase == "waiting_for_provider_creation" and state in _READY_PROVISIONING_STATES:
            client.configure_auth(app_name)
            with runtime.get_session() as session:
                deployment = owned(session, DEPLOYMENT_LIFECYCLE_LANE, parsed, token)
                if deployment is None:
                    return
                deployment.phase = "waiting_for_provider"
                deployment.progress = {
                    "message": "Deployment authentication configured",
                    "percent": 45,
                }
                schedule_successor(
                    session,
                    DEPLOYMENT_LIFECYCLE_LANE,
                    deployment,
                    settings.model_serving_poll_interval_seconds,
                )
                session.add(deployment)
                commit_deployment(session)
            return
        provider_ready = state in _READY_PROVISIONING_STATES and fqdn is not None
        health = probe_model_health(fqdn) if provider_ready and fqdn is not None else None
        if health is not None and (
            health.get("status") != "ready"
            or str(health.get("model_version_id") or "") != expected_model_version_id
            or str(health.get("runtime") or "") != expected_runtime
        ):
            raise RuntimeError("Azure model health identity does not match its deployment")
        ready = health is not None
        with runtime.get_session() as session:
            deployment = owned(session, DEPLOYMENT_LIFECYCLE_LANE, parsed, token)
            if deployment is None:
                return
            require_serving_intent(session, deployment)
            deployment.provider_resource_id = str(provider.get("id") or "") or None
            deployment.provider_fqdn = fqdn
            deployment.progress = {
                "message": (
                    "Live model is ready"
                    if ready
                    else "Azure app is ready; model is loading"
                    if provider_ready
                    else f"Azure status: {state}"
                ),
                "percent": 100 if ready else 70,
            }
            if ready:
                mark_deployment_ready(session, deployment)
            else:
                schedule_successor(
                    session,
                    DEPLOYMENT_LIFECYCLE_LANE,
                    deployment,
                    settings.model_serving_poll_interval_seconds,
                )
            session.add(deployment)
            record_deployment_telemetry(
                session,
                deployment=deployment,
                provider_status=state,
                metrics={
                    "provider_state": provider,
                    "fqdn_assigned": fqdn is not None,
                    "runtime_health": health,
                },
            )
            commit_deployment(session)
    except HTTPException as exc:
        schedule_failed_cleanup(parsed, token, "model_content_unavailable", exc)
    except Exception as exc:
        logger.exception("Failed to reconcile model deployment %s", parsed)
        retry_reconciliation(parsed, token, exc)


@dramatiq.actor(queue_name="modeling", max_retries=0, time_limit=120_000)
@_with_model_deployment_branch
def stop_model_deployment(deployment_id: str, claim_token: str | None = None) -> None:
    """Delete the provider app and persist terminal stopped state."""

    parsed = _parse_deployment_id(deployment_id)
    if parsed is None:
        return
    token = begin_attempt(
        runtime.get_session,
        DEPLOYMENT_LIFECYCLE_LANE,
        parsed,
        claim_token,
        lease_seconds=execution_lease_seconds(stop_model_deployment),
    )
    if token is None:
        return
    try:
        with runtime.get_session() as session:
            deployment = owned(session, DEPLOYMENT_LIFECYCLE_LANE, parsed, token)
            if deployment is None or deployment.status in TERMINAL_DEPLOYMENT_STATUSES:
                return
            app_name = deployment.provider_app_name
            deployment.status = "stopping"
            deployment.phase = "deleting_container_app"
            deployment.progress = {
                "message": "Deleting Azure Container App",
                "percent": 90,
                "stop_failures": int(deployment.progress.get("stop_failures") or 0),
            }
            session.add(deployment)
            commit_deployment(session)
        client = _client()
        client.delete_app(app_name)
        if client.get_app_or_none(app_name) is not None:
            retry_stop(parsed, token, None)
            return
        with runtime.get_session() as session:
            deployment = owned(session, DEPLOYMENT_LIFECYCLE_LANE, parsed, token)
            if deployment is None:
                return
            deployment.status = "stopped"
            MODEL_DEPLOYMENT_TRANSITIONS.labels(state="stopped").inc()
            deployment.phase = (
                "stopped_after_failure" if deployment.terminal_error_code else "stopped"
            )
            deployment.progress = {"message": "Deployment stopped", "percent": 100}
            deployment.stopped_at = utcnow()
            deployment.cost_reconciliation_status = "pending"
            deployment.cost_next_attempt_at = first_attempt_at(deployment.stopped_at)
            release(DEPLOYMENT_LIFECYCLE_LANE, deployment, None)
            session.add(deployment)
            record_deployment_telemetry(
                session,
                deployment=deployment,
                provider_status="Stopped",
                metrics={"cleanup_after_failure": deployment.terminal_error_code is not None},
            )
            publish_and_persist(
                session,
                build_domain_event(
                    "model.deployment.stopped",
                    actor_id=deployment.requested_by,
                    asset_kind="model",
                    asset_id=deployment.model_id,
                    project_id=deployment.project_id,
                    tenant_id=deployment.tenant_id,
                    payload={
                        "deployment_id": str(deployment.id),
                        "after_failure": deployment.terminal_error_code is not None,
                    },
                ),
            )
            commit_deployment(session)
    except Exception as exc:
        logger.exception("Failed to stop model deployment %s", parsed)
        retry_stop(parsed, token, exc)


def send_model_deployment_message(
    deployment_id: uuid.UUID, status: str | None, claim_token: str, *, delay_seconds: float = 0
) -> None:
    """Enqueue the one message a claim allows, chosen by the status the token was written in."""

    actor = {
        "queued": provision_model_deployment,
        "provisioning": reconcile_model_deployment,
    }.get(status or "", stop_model_deployment)
    delay_ms = int(delay_seconds * 1000)
    tenant_id = deployment_tenant_id(deployment_id)
    with tenant_scope(tenant_id):
        actor.send_with_options(
            args=(str(deployment_id), claim_token),
            delay=delay_ms or None,
            tenant_id=str(tenant_id) if tenant_id is not None else None,
        )


def dispatch_model_deployment(
    deployment_id: uuid.UUID, *, session_factory: Callable[[], Session] | None = None
) -> bool:
    """Dispatch a deployment now unless a message or attempt already holds it.

    Called right after a deployment is created or a stop is requested, so the
    work does not wait for the next recovery sweep. False means another claim
    holds the deployment and will act on it. API callers pass their own
    ``session_factory``; workers and scripts use the worker pool.
    """

    factory = session_factory or runtime.get_session
    with (
        selected_branch_scope(deployment_branch_id(deployment_id, factory)),
        factory() as session,
    ):
        claim = claim_row(
            session,
            DEPLOYMENT_LIFECYCLE_LANE,
            deployment_id,
            now=utcnow(),
            lease_seconds=DISPATCH_LEASE_SECONDS,
        )
        if claim is None:
            return False
        send_model_deployment_message(deployment_id, claim.status, claim.token)
    return True


__all__ = [
    "dispatch_model_deployment",
    "provision_model_deployment",
    "reconcile_model_deployment",
    "send_model_deployment_message",
    "stop_model_deployment",
]
