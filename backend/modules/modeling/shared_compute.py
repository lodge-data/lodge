"""Reuse an existing same-tenant live serving container for identical managed models."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelAsset, ModelRelease, ModelVersion
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferencePolicy,
    ModelServingProfile,
)
from backend.modules.modeling.serving_runtimes import ServingRuntimeError, runtime_for_model

SHARED_PROVIDER_DEPLOYMENT_KEY = "shared_provider_deployment_id"
SHARED_PROVIDER_VERSION_KEY = "shared_provider_model_version_id"
_ACTIVE_SHARED_CONSUMER_STATUSES = ("queued", "provisioning", "ready", "stopping")


def shared_provider_identity(deployment: ModelDeployment) -> tuple[uuid.UUID, uuid.UUID] | None:
    """Return ``(host_deployment_id, host_version_id)`` for a tenant-shared binding."""

    if deployment.provider_resource_id is not None:
        return None
    progress = deployment.progress if isinstance(deployment.progress, dict) else {}
    raw_deployment = progress.get(SHARED_PROVIDER_DEPLOYMENT_KEY)
    raw_version = progress.get(SHARED_PROVIDER_VERSION_KEY)
    if not isinstance(raw_deployment, str) or not isinstance(raw_version, str):
        return None
    try:
        return uuid.UUID(raw_deployment), uuid.UUID(raw_version)
    except ValueError:
        return None


def is_shared_provider_binding(deployment: ModelDeployment) -> bool:
    return shared_provider_identity(deployment) is not None


def find_reusable_tenant_deployment(
    session: Session,
    *,
    model: ModelAsset,
    version: ModelVersion,
    profile: ModelServingProfile,
    runtime_key: str,
) -> ModelDeployment | None:
    """Find a ready Main container in the same tenant serving the exact same managed model.

    Reuse is restricted to immutable ``managed_import`` / ``approved_custom``
    models within the same non-null tenant, sharing the exact same artifact,
    manifest, environment lock, serving profile, region, task type, and runtime.
    """

    if (
        model.tenant_id is None
        or version.source_kind != "managed_import"
        or version.runtime_kind != "approved_custom"
        or not version.artifact_sha256
        or not version.manifest_sha256
        or not version.environment_lock_sha256
    ):
        return None
    rows = session.exec(
        select(ModelDeployment, ModelAsset, ModelVersion)
        .join(ModelAsset, col(ModelDeployment.model_id) == col(ModelAsset.id))
        .join(ModelVersion, col(ModelDeployment.model_version_id) == col(ModelVersion.id))
        .where(
            ModelDeployment.tenant_id == model.tenant_id,
            ModelDeployment.provider == "azure_container_apps",
            ModelDeployment.status == "ready",
            ModelDeployment.serving_profile_id == profile.id,
            ModelDeployment.region == profile.region,
            col(ModelDeployment.provider_resource_id).is_not(None),
            col(ModelDeployment.provider_fqdn).is_not(None),
            col(ModelDeployment.cancel_requested_at).is_(None),
            main_owned_clause(ModelDeployment),
            main_owned_clause(ModelAsset),
            main_owned_clause(ModelVersion),
            ModelVersion.source_kind == "managed_import",
            ModelVersion.runtime_kind == "approved_custom",
            ModelVersion.artifact_sha256 == version.artifact_sha256,
            ModelVersion.manifest_sha256 == version.manifest_sha256,
            ModelVersion.environment_lock_sha256 == version.environment_lock_sha256,
            ModelAsset.task_type == model.task_type,
        )
        .order_by(col(ModelDeployment.created_at), col(ModelDeployment.id))
        .execution_options(include_all_project_branches=True)
    ).all()
    for candidate, candidate_model, candidate_version in rows:
        try:
            candidate_runtime = runtime_for_model(candidate_model, candidate_version)
        except ServingRuntimeError:
            continue
        if candidate_runtime.key == runtime_key:
            return candidate
    return None


def shared_provider_ready(session: Session, deployment: ModelDeployment) -> bool:
    """True unless ``deployment`` is a tenant-shared binding whose host is no longer live."""

    identity = shared_provider_identity(deployment)
    if identity is None:
        return True
    host_id, host_version_id = identity
    host = session.exec(
        select(ModelDeployment)
        .where(
            ModelDeployment.id == host_id,
            ModelDeployment.tenant_id == deployment.tenant_id,
            main_owned_clause(ModelDeployment),
        )
        .execution_options(include_all_project_branches=True)
    ).one_or_none()
    return (
        host is not None
        and host.status == "ready"
        and host.cancel_requested_at is None
        and host.model_version_id == host_version_id
        and host.provider_resource_id is not None
        and bool(host.provider_fqdn)
        and host.provider_fqdn == deployment.provider_fqdn
    )


def active_shared_consumer_count(session: Session, deployment: ModelDeployment) -> int:
    """Count active same-tenant deployments currently sharing ``deployment``'s container."""

    if deployment.provider_resource_id is None or deployment.tenant_id is None:
        return 0
    return int(
        session.exec(
            select(func.count())
            .select_from(ModelDeployment)
            .where(
                ModelDeployment.tenant_id == deployment.tenant_id,
                ModelDeployment.id != deployment.id,
                col(ModelDeployment.status).in_(_ACTIVE_SHARED_CONSUMER_STATUSES),
                col(ModelDeployment.provider_resource_id).is_(None),
                col(ModelDeployment.progress)[SHARED_PROVIDER_DEPLOYMENT_KEY].astext
                == str(deployment.id),
            )
            .execution_options(include_all_project_branches=True)
        ).one()
    )


def shared_binding_progress(
    host: ModelDeployment, *, runtime_selection_source: str
) -> dict[str, Any]:
    return {
        "message": "Sharing live model compute",
        "percent": 100,
        "runtime_selection_source": runtime_selection_source,
        SHARED_PROVIDER_DEPLOYMENT_KEY: str(host.id),
        SHARED_PROVIDER_VERSION_KEY: str(host.model_version_id),
    }


def build_shared_tenant_deployment(
    *,
    host: ModelDeployment,
    model: ModelAsset,
    version: ModelVersion,
    release: ModelRelease,
    profile: ModelServingProfile,
    policy: ModelInferencePolicy,
    actor_id: uuid.UUID,
    runtime_selection_source: str,
) -> ModelDeployment:
    """Create a ready consumer binding reusing ``host``'s live Azure Container App."""

    return ModelDeployment(
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        project_branch_id=model.project_branch_id,
        model_id=model.id,
        model_version_id=version.id,
        model_release_id=release.id,
        serving_profile_id=profile.id,
        inference_policy_id=policy.id,
        channel=release.channel,
        status="ready",
        phase="ready_shared",
        progress=shared_binding_progress(host, runtime_selection_source=runtime_selection_source),
        provider="azure_container_apps",
        provider_resource_id=None,
        provider_app_name=host.provider_app_name,
        provider_fqdn=host.provider_fqdn,
        region=host.region,
        min_replicas=0,
        max_replicas=profile.max_replicas,
        serving_manifest_key=host.serving_manifest_key,
        serving_manifest_sha256=host.serving_manifest_sha256,
        cost_reconciliation_status="shared_usage",
        provisioned_at=utcnow(),
        requested_by=actor_id,
    )


__all__ = [
    "SHARED_PROVIDER_DEPLOYMENT_KEY",
    "SHARED_PROVIDER_VERSION_KEY",
    "active_shared_consumer_count",
    "build_shared_tenant_deployment",
    "find_reusable_tenant_deployment",
    "is_shared_provider_binding",
    "shared_binding_progress",
    "shared_provider_identity",
    "shared_provider_ready",
]
