"""Transactional live-deployment admission and immutable serving manifests."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelAsset, ModelRelease, ModelVersion
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferencePolicy,
    ModelServingProfile,
)
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.modeling.lifecycle_lanes import wake_if_idle
from backend.modules.modeling.managed_specs import spec_for_version
from backend.modules.modeling.runtime_resolution import (
    RuntimeCatalogError,
    resolve_serving_profile,
)
from backend.modules.modeling.serving_artifacts import serving_blob_url
from backend.modules.modeling.serving_contracts import ModelDeploymentCreate
from backend.modules.modeling.serving_intents import register_intent
from backend.modules.modeling.serving_runtimes import ServingRuntimeError, runtime_for_model
from backend.modules.modeling.shared_compute import (
    active_shared_consumer_count,
    build_shared_tenant_deployment,
    find_reusable_tenant_deployment,
    is_shared_provider_binding,
)
from backend.modules.modeling.snapshot_access import require_version
from backend.modules.object_storage import (
    ObjectStorageError,
    get_object_storage,
    project_storage_scope,
)
from backend.modules.project_branches.scope_refusals import cross_scope_write_detail

ACTIVE_DEPLOYMENT_STATUSES = {"queued", "provisioning", "ready", "stopping"}


class ModelDeploymentError(ValueError):
    """Stable deployment rejection translated directly at the API boundary."""

    def __init__(self, code: str, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _policy_for_update(session: Session, model: ModelAsset) -> ModelInferencePolicy:
    common = [
        ModelInferencePolicy.tenant_id == model.tenant_id,
        ModelInferencePolicy.enabled,
    ]
    policy = session.exec(
        select(ModelInferencePolicy)
        .where(*common, ModelInferencePolicy.project_id == model.project_id)
        .with_for_update()
    ).one_or_none()
    if policy is None:
        policy = session.exec(
            select(ModelInferencePolicy)
            .where(*common, col(ModelInferencePolicy.project_id).is_(None))
            .with_for_update()
        ).one_or_none()
    if policy is None:
        raise ModelDeploymentError(
            "inference_policy_missing",
            "No enabled model inference policy covers this project",
            status_code=409,
        )
    return policy


def _active_release(
    session: Session,
    *,
    model: ModelAsset,
    channel: str,
) -> tuple[ModelRelease, ModelVersion]:
    release = session.exec(
        select(ModelRelease).where(
            ModelRelease.model_id == model.id,
            ModelRelease.channel == channel,
            col(ModelRelease.superseded_at).is_(None),
        )
    ).one_or_none()
    if release is None:
        raise ModelDeploymentError(
            "release_not_found", "Active model release not found", status_code=404
        )
    version = session.get(ModelVersion, release.model_version_id)
    if (
        version is None
        or version.model_id != model.id
        or version.project_branch_id != model.project_branch_id
        or version.state != "approved"
    ):
        raise ModelDeploymentError(
            "release_version_invalid",
            "The active release does not reference an approved branch-local model version",
            status_code=409,
        )
    try:
        runtime_for_model(model, version)
    except ServingRuntimeError as exc:
        raise ModelDeploymentError(
            "serving_runtime_unsupported", str(exc), status_code=409
        ) from exc
    return release, version


def _profile_and_policy(
    session: Session,
    *,
    model: ModelAsset,
    profile_id: uuid.UUID,
) -> tuple[ModelServingProfile, ModelInferencePolicy]:
    policy = _policy_for_update(session, model)
    profile = session.get(ModelServingProfile, profile_id)
    if profile is None or not profile.enabled or profile.tenant_id != model.tenant_id:
        raise ModelDeploymentError(
            "serving_profile_not_found", "Serving profile not found", status_code=404
        )
    try:
        allowed_ids = {uuid.UUID(value) for value in policy.allowed_profile_ids}
    except ValueError as exc:
        raise ModelDeploymentError(
            "inference_policy_invalid",
            "Inference policy contains an invalid serving profile identifier",
            status_code=409,
        ) from exc
    if profile.id not in allowed_ids or profile.region.lower() not in policy.allowed_regions:
        raise ModelDeploymentError(
            "serving_profile_forbidden",
            "Serving profile is not allowed by the active inference policy",
            status_code=403,
        )
    active_query = select(ModelDeployment).where(
        ModelDeployment.tenant_id == model.tenant_id,
        col(ModelDeployment.status).in_(ACTIVE_DEPLOYMENT_STATUSES),
    )
    if policy.project_id is not None:
        active_query = active_query.where(ModelDeployment.project_id == model.project_id)
    if len(session.exec(active_query).all()) >= policy.max_active_deployments:
        raise ModelDeploymentError(
            "deployment_quota_exceeded",
            "Active live-model deployment quota is exhausted",
            status_code=409,
        )
    return profile, policy


def _serving_manifest(
    *,
    deployment_id: uuid.UUID,
    model: ModelAsset,
    release: ModelRelease,
    version: ModelVersion,
) -> tuple[bytes, str]:
    tenant_id = model.tenant_id
    if tenant_id is None:
        raise ModelDeploymentError(
            "serving_tenant_missing",
            "Live model serving requires a tenant-owned model",
            status_code=409,
        )
    if version.environment_lock_key is None:
        raise ModelDeploymentError(
            "environment_missing",
            "This model version has no frozen environment and cannot be served live",
            status_code=409,
        )
    environment_bytes = get_object_storage().get(version.environment_lock_key)
    if hashlib.sha256(environment_bytes).hexdigest() != version.environment_lock_sha256:
        raise ModelDeploymentError(
            "environment_hash_mismatch",
            "Frozen model environment failed content verification",
            status_code=409,
        )
    try:
        environment = json.loads(environment_bytes)
    except json.JSONDecodeError as exc:
        raise ModelDeploymentError(
            "environment_invalid", "Frozen model environment is not valid JSON", status_code=409
        ) from exc
    if not isinstance(environment, dict) or not environment:
        raise ModelDeploymentError(
            "environment_invalid", "Frozen model environment is empty or invalid", status_code=409
        )
    try:
        runtime = runtime_for_model(model, version)
    except ServingRuntimeError as exc:
        raise ModelDeploymentError(
            "serving_runtime_unsupported", str(exc), status_code=409
        ) from exc
    managed_spec = spec_for_version(version) if runtime.role else None
    artifact_manifest = managed_spec.manifest if managed_spec else None
    artifacts = []
    if runtime.role:
        if not isinstance(artifact_manifest, dict) or not isinstance(
            artifact_manifest.get("files"), list
        ):
            raise ModelDeploymentError(
                "managed_artifact_manifest_invalid",
                "Managed model omits its complete artifact manifest",
                status_code=409,
            )
        prefix = version.artifact_key.rsplit("/", 1)[0]
        for item in artifact_manifest["files"]:
            if not isinstance(item, dict):
                raise ModelDeploymentError(
                    "managed_artifact_manifest_invalid",
                    "Managed artifact entry is invalid",
                    status_code=409,
                )
            path = str(item.get("path") or "")
            sha256 = str(item.get("sha256") or "")
            size_bytes = int(item.get("size_bytes") or 0)
            if (
                not path
                or path.startswith("/")
                or ".." in path.split("/")
                or len(sha256) != 64
                or size_bytes < 1
            ):
                raise ModelDeploymentError(
                    "managed_artifact_manifest_invalid",
                    "Managed artifact entry is unsafe",
                    status_code=409,
                )
            artifacts.append(
                {
                    "path": path,
                    "url": serving_blob_url(tenant_id, f"{prefix}/{path}", sha256),
                    "storage_key": f"{prefix}/{path}",
                    "sha256": sha256,
                    "size_bytes": size_bytes,
                }
            )
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "deployment_id": str(deployment_id),
        "model_id": str(model.id),
        "model_version_id": str(version.id),
        "model_release_id": str(release.id),
        "channel": release.channel,
        "task_type": model.task_type,
        "runtime": {"kind": runtime.key, "role": runtime.role},
        "input_schema": model.input_schema,
        "output_schema": model.output_schema,
        "artifact": {
            "url": serving_blob_url(tenant_id, version.artifact_key, version.artifact_sha256),
            "storage_key": version.artifact_key,
            "sha256": version.artifact_sha256,
            "size_bytes": version.artifact_size_bytes,
        },
        "environment": environment,
    }
    if artifacts:
        manifest["artifacts"] = artifacts
    if managed_spec:
        manifest["runtime"].update(
            {
                "served_model_id": managed_spec.served_model_id,
                "identity_sha256": managed_spec.runtime_identity_sha256,
            }
        )
    payload = _canonical_json(manifest)
    return payload, hashlib.sha256(payload).hexdigest()


def _require_owner_scope(owned: ModelAsset | ModelDeployment, *, action: str) -> None:
    """A branch may infer against a Main deployment it inherits; it never manages one."""
    detail = cross_scope_write_detail(owned, noun="model deployment", action=action)
    if detail is not None:
        raise ModelDeploymentError("deployment_owned_by_another_scope", detail, status_code=409)


def create_model_deployment(
    session: Session,
    *,
    model: ModelAsset,
    actor_id: uuid.UUID,
    body: ModelDeploymentCreate,
) -> ModelDeployment:
    """Admit one released version and persist its scale-to-zero desired state."""

    _require_owner_scope(model, action="deploy it")
    release, version = _active_release(session, model=model, channel=body.channel)
    require_version(session, version)
    try:
        selection = resolve_serving_profile(
            session,
            model=model,
            override=body.serving_profile_id,
        )
    except RuntimeCatalogError as exc:
        raise ModelDeploymentError(exc.code, exc.message, status_code=exc.status_code) from exc
    profile, policy = _profile_and_policy(session, model=model, profile_id=selection.profile_id)
    try:
        runtime = runtime_for_model(model, version)
    except ServingRuntimeError as exc:
        raise ModelDeploymentError(
            "serving_runtime_unsupported", str(exc), status_code=409
        ) from exc
    if profile.runtime_kind != runtime.key:
        raise ModelDeploymentError(
            "serving_profile_runtime_mismatch",
            "Serving profile does not support this model runtime",
            status_code=409,
        )
    if runtime.uses_gpu_environment and profile.accelerator_count < 1:
        raise ModelDeploymentError(
            "serving_profile_accelerator_missing",
            "This model runtime requires a GPU serving profile",
            status_code=409,
        )
    reusable_host = find_reusable_tenant_deployment(
        session,
        model=model,
        version=version,
        profile=profile,
        runtime_key=runtime.key,
    )
    if reusable_host is not None:
        deployment = build_shared_tenant_deployment(
            host=reusable_host,
            model=model,
            version=version,
            release=release,
            profile=profile,
            policy=policy,
            actor_id=actor_id,
            runtime_selection_source=selection.source,
        )
        session.add(deployment)
        session.flush()
        register_intent(session, deployment)
        publish_and_persist(
            session,
            build_domain_event(
                "model.deployment.ready",
                actor_id=actor_id,
                asset_kind="model",
                asset_id=model.id,
                project_id=model.project_id,
                tenant_id=model.tenant_id,
                payload={
                    "deployment_id": str(deployment.id),
                    "model_version_id": str(version.id),
                    "channel": release.channel,
                    "serving_profile_id": str(profile.id),
                    "runtime_selection_source": selection.source,
                    "shared_provider_deployment_id": str(reusable_host.id),
                },
            ),
        )
        return deployment
    deployment_id = uuid.uuid4()
    # The model row owns its artifacts. A system administrator acting without a
    # tenant header has no ambient storage scope, so bind the model's own.
    try:
        with project_storage_scope(model.tenant_id, model.project_id):
            manifest_bytes, manifest_hash = _serving_manifest(
                deployment_id=deployment_id,
                model=model,
                release=release,
                version=version,
            )
            manifest_key = f"models/deployments/{deployment_id}/manifest-{manifest_hash}.json"
            get_object_storage().put(manifest_key, manifest_bytes, content_type="application/json")
    except ObjectStorageError as exc:
        raise ModelDeploymentError(
            "serving_manifest_unavailable",
            "The serving manifest could not be stored; no deployment was created",
            status_code=503,
        ) from exc
    deployment = ModelDeployment(
        id=deployment_id,
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        project_branch_id=model.project_branch_id,
        model_id=model.id,
        model_version_id=version.id,
        model_release_id=release.id,
        serving_profile_id=profile.id,
        inference_policy_id=policy.id,
        channel=release.channel,
        status="queued",
        phase="admitted",
        progress={
            "message": "Deployment admitted",
            "percent": 0,
            "runtime_selection_source": selection.source,
        },
        provider_app_name=f"lodge-md-{deployment_id.hex[:20]}",
        region=profile.region,
        min_replicas=0,
        max_replicas=profile.max_replicas,
        serving_manifest_key=manifest_key,
        serving_manifest_sha256=manifest_hash,
        requested_by=actor_id,
    )
    session.add(deployment)
    session.flush()
    register_intent(session, deployment)
    publish_and_persist(
        session,
        build_domain_event(
            "model.deployment.queued",
            actor_id=actor_id,
            asset_kind="model",
            asset_id=model.id,
            project_id=model.project_id,
            tenant_id=model.tenant_id,
            payload={
                "deployment_id": str(deployment.id),
                "model_version_id": str(version.id),
                "channel": release.channel,
                "serving_profile_id": str(profile.id),
                "runtime_selection_source": selection.source,
                "min_replicas": 0,
                "max_replicas": profile.max_replicas,
            },
        ),
    )
    return deployment


def request_model_deployment_stop(
    session: Session,
    *,
    deployment: ModelDeployment,
    actor_id: uuid.UUID,
) -> None:
    from backend.modules.modeling.publication_access import deployment_publication

    _require_owner_scope(deployment, action="stop it")
    if deployment.status in {"stopped", "failed"}:
        return
    if deployment_publication(session, deployment.id) is not None or is_shared_provider_binding(
        deployment
    ):
        deployment.status = "stopped"
        deployment.phase = "shared_binding_stopped"
        deployment.stopped_at = utcnow()
        deployment.cancel_requested_at = deployment.stopped_at
        deployment.actual_cost_microusd = deployment.accrued_cost_microusd
        deployment.cost_reconciliation_status = "shared_usage"
        deployment.lifecycle_claim_token = None
        deployment.lifecycle_next_at = None
    else:
        if active_shared_consumer_count(session, deployment) > 0:
            raise ModelDeploymentError(
                "shared_deployment_in_use",
                "Other active deployments in this organization share this live container; "
                "stop them before stopping this deployment",
                status_code=409,
            )
        if deployment.cancel_requested_at is None:
            deployment.cancel_requested_at = utcnow()
        deployment.status = "stopping"
        deployment.phase = "stop_requested"
        deployment.progress = {**deployment.progress, "message": "Deployment stop requested"}
        wake_if_idle(deployment)
    session.add(deployment)
    publish_and_persist(
        session,
        build_domain_event(
            "model.deployment.stop_requested",
            actor_id=actor_id,
            asset_kind="model",
            asset_id=deployment.model_id,
            project_id=deployment.project_id,
            tenant_id=deployment.tenant_id,
            payload={"deployment_id": str(deployment.id)},
        ),
    )
