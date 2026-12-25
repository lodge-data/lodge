"""Observe the exact ready provider; desired environment settings are not an attestation."""

from dataclasses import replace

import httpx
from fastapi import HTTPException
from sqlmodel import Session, select

from backend.config import settings
from backend.core.auth.asset_capability import verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_visibility import is_main_owned, main_owned_clause
from backend.models.modeling.cards import ModelCardRevision
from backend.models.modeling.lifecycle import ModelAsset
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferencePolicy,
    ModelServingProfile,
)
from backend.modules.modeling.azure_container_apps import (
    AzureContainerAppsClient,
    AzureContainerAppsConfig,
    AzureContainerAppsRequestError,
    build_container_app_payload,
    container_app_state,
)
from backend.modules.modeling.azure_container_apps_auth import build_container_app_auth
from backend.modules.modeling.deployments import ModelDeploymentError, _active_release
from backend.modules.modeling.managed_specs import canonical_hash
from backend.modules.modeling.publication_footprint import provider_footprint
from backend.modules.modeling.publication_profiles import resource_profile
from backend.modules.modeling.runtime_resolution import (
    RuntimeCatalogError,
    _validate_model_compatibility,
)
from backend.modules.modeling.serving_runtimes import runtime_for_model
from backend.modules.modeling.snapshot_access import require_version


def observe_publication_provider(session: Session, deployment: ModelDeployment, actor: AuthUser):
    model = session.get(ModelAsset, deployment.model_id)
    if model is None or model.archived_at is not None:
        raise HTTPException(404, "Original model unavailable")
    verify_project_capability(session, model.project_id, actor, "model.read")
    verify_project_capability(session, model.project_id, actor, "model.release")
    try:
        release, version = _active_release(session, model=model, channel=deployment.channel)
    except ModelDeploymentError as exc:
        raise HTTPException(409, "Exact active approved provider release required") from exc
    if (
        deployment.status != "ready"
        or deployment.tenant_id is None
        or not is_main_owned(deployment, session)
        or not is_main_owned(model, session)
        or not is_main_owned(version, session)
        or not is_main_owned(release, session)
        or deployment.project_id != model.project_id
        or version.project_id != model.project_id
        or release.project_id != model.project_id
        or deployment.tenant_id != model.tenant_id
        or version.tenant_id != model.tenant_id
        or release.tenant_id != model.tenant_id
        or deployment.model_release_id != release.id
        or deployment.model_version_id != version.id
        or version.retired_at is not None
    ):
        raise HTTPException(409, "Exact active approved provider release required")
    card = session.exec(
        select(ModelCardRevision).where(
            ModelCardRevision.model_version_id == version.id,
            ModelCardRevision.model_id == model.id,
            ModelCardRevision.project_id == model.project_id,
            ModelCardRevision.tenant_id == model.tenant_id,
            main_owned_clause(ModelCardRevision),
            ModelCardRevision.review_status == "approved",
        )
    ).first()
    if card is None:
        raise HTTPException(409, "The exact approved model card is unavailable")
    require_version(session, version)
    runtime = runtime_for_model(model, version)
    profile = session.get(ModelServingProfile, deployment.serving_profile_id)
    if (
        profile is None
        or not profile.enabled
        or profile.tenant_id != model.tenant_id
        or profile.region.lower() != deployment.region.lower()
    ):
        raise HTTPException(409, "Original provider profile unavailable")
    policy = session.get(ModelInferencePolicy, deployment.inference_policy_id)
    if (
        policy is None
        or not policy.enabled
        or policy.tenant_id != model.tenant_id
        or policy.project_id not in (None, model.project_id)
        or str(profile.id) not in policy.allowed_profile_ids
        or profile.region.lower() not in policy.allowed_regions
    ):
        raise HTTPException(409, "Original provider inference policy unavailable")
    try:
        _validate_model_compatibility(
            session, model=model, compute_profile=None, serving_profile=profile
        )
    except RuntimeCatalogError as exc:
        raise HTTPException(409, "Original provider runtime profile is incompatible") from exc
    config = AzureContainerAppsConfig.from_settings(settings).for_runtime(runtime, settings)
    with httpx.Client(timeout=5.0) as transport:
        client = AzureContainerAppsClient(config, transport=transport)
        try:
            actual = {
                **client.get_app(deployment.provider_app_name),
                "auth_config": client.get_auth(deployment.provider_app_name),
            }
        except AzureContainerAppsRequestError as exc:
            raise HTTPException(
                409, "Observed provider identity or authentication unavailable"
            ) from exc
    state, fqdn = container_app_state(actual)
    properties = actual.get("properties") or {}
    ready = properties.get("latestReadyRevisionName")
    containers = (properties.get("template") or {}).get("containers") or []
    traffic = ((properties.get("configuration") or {}).get("ingress") or {}).get("traffic") or []
    environment = (
        {entry.get("name"): entry.get("value") for entry in containers[0].get("env", [])}
        if len(containers) == 1
        else {}
    )
    if (
        state != "Succeeded"
        or fqdn != deployment.provider_fqdn
        or not deployment.provider_resource_id
        or str(actual.get("id", "")).lower() != deployment.provider_resource_id.lower()
        or str(actual["auth_config"].get("id", "")).lower()
        != (deployment.provider_resource_id + "/authConfigs/current").lower()
        or not isinstance(ready, str)
        or not ready
        or ready != properties.get("latestRevisionName")
        or len(containers) != 1
        or containers[0].get("name") != "model"
        or not isinstance(containers[0].get("image"), str)
        or "@sha256:" not in containers[0]["image"]
        or len(traffic) != 1
        or traffic[0].get("weight") != 100
        or not (traffic[0].get("latestRevision") is True or traffic[0].get("revisionName") == ready)
        or environment.get("LODGE_MODEL_DEPLOYMENT_ID") != str(deployment.id)
        or environment.get("LODGE_MODEL_MANIFEST_SHA256") != deployment.serving_manifest_sha256
    ):
        raise HTTPException(409, "Observed provider identity is incomplete, changing, or different")
    expected = build_container_app_payload(
        config=replace(config, image=containers[0]["image"]),
        location=deployment.region,
        app_name=deployment.provider_app_name,
        deployment_id=str(deployment.id),
        model_id=str(model.id),
        model_version_id=str(version.id),
        project_id=str(model.project_id),
        manifest_url=environment.get("LODGE_MODEL_MANIFEST_URL", ""),
        manifest_sha256=deployment.serving_manifest_sha256,
        cpu_millicores=profile.cpu_millicores,
        memory_mib=profile.memory_mib,
        max_replicas=deployment.max_replicas,
        concurrent_requests=profile.concurrent_requests,
        max_request_rows=profile.max_request_rows,
        max_request_bytes=profile.max_request_bytes,
        workload_profile_name=profile.workload_profile_name,
    )
    expected["auth_config"] = build_container_app_auth(config)
    try:
        footprint = provider_footprint(actual)
        desired = provider_footprint(expected)
        # The native builder leaves Azure's ephemeral allocation unspecified.
        # Preserve it in the certified footprint so a later allocation change is refused.
        desired["ephemeral_storage_mib"] = footprint["ephemeral_storage_mib"]
        if footprint != desired:
            raise ValueError("Native provider footprint differs")
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise HTTPException(409, "Observed provider resource or admission limits changed") from exc
    return (
        model,
        version,
        {
            "deployment_id": str(deployment.id),
            "model_version_id": str(version.id),
            "policy_id": str(deployment.inference_policy_id),
            "fqdn": deployment.provider_fqdn,
            "app_name": deployment.provider_app_name,
            "region": deployment.region,
            "image": containers[0]["image"],
            "provider_revision": ready,
            "resource_id": deployment.provider_resource_id,
            "serving_manifest_key": deployment.serving_manifest_key,
            "serving_manifest_sha256": deployment.serving_manifest_sha256,
            "resource_profile": resource_profile(profile),
            "provider_footprint_sha256": canonical_hash(footprint),
        },
    )
