"""Integration tests for same-tenant shared compute reuse across identical managed models."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelAsset, ModelRelease, ModelVersion
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferencePolicy,
    ModelServingProfile,
)
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.modeling.deployments import (
    ModelDeploymentError,
    create_model_deployment,
    request_model_deployment_stop,
)
from backend.modules.modeling.errors import ModelInferenceError
from backend.modules.modeling.inference_admission import admit_inference
from backend.modules.modeling.managed_specs import canonical_hash, registration_evidence
from backend.modules.modeling.publication_access import (
    dedicated_deployment_only,
    provider_response_identity,
)
from backend.modules.modeling.serving_contracts import ModelDeploymentCreate
from backend.modules.modeling.serving_intents import register_intent
from backend.modules.modeling.snapshot_access import capture_version
from backend.tests.support.model_inference_fixtures import model_actor as model_actor

pytestmark = pytest.mark.integration

_ARTIFACT_SHA = "a" * 64
_RUNTIME_ID_SHA = "d" * 64


def _seed_managed_m3_model(
    session: Session,
    *,
    project: Project,
    actor: User,
    artifact_sha: str = _ARTIFACT_SHA,
) -> tuple[ModelAsset, ModelVersion, ModelRelease]:
    model = ModelAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Lodge M3 Resolution {uuid.uuid4().hex[:6]}",
        task_type="classification",
        target_column="resolution_outcome",
        input_schema={"columns": [{"name": "left_text", "dtype": "string"}]},
        output_schema={"columns": [{"name": "outcome", "dtype": "string"}]},
        training_spec={
            "kind": "lodge_managed_import",
            "served_model_id": "m3-distill-prod-v1",
            "manifest": {"files": []},
            "environment_lock": {"max_length": 512},
            "runtime_identity_sha256": _RUNTIME_ID_SHA,
        },
        release_policy={
            "resolution_scorer": {
                "enabled": True,
                "default": True,
                "channel": "production",
                "served_model_id": "m3-distill-prod-v1",
                "render_version": 7,
            }
        },
        created_by=actor.id,
        updated_by=actor.id,
    )
    session.add(model)
    session.flush()
    manifest = {
        "files": [{"path": "reranker_meta.json", "sha256": _RUNTIME_ID_SHA, "size_bytes": 64}]
    }
    env_lock = {"max_length": 512}
    spec_payload = json.dumps(
        {
            "name": model.name,
            "description": "Managed M3 resolution model",
            "role": "resolution_scorer",
            "served_model_id": "m3-distill-prod-v1",
            "version": 1,
            "artifact_key": f"models/{model.id}/m3.bin",
            "artifact_sha256": artifact_sha,
            "runtime_identity_sha256": _RUNTIME_ID_SHA,
            "artifact_size_bytes": 1024,
            "manifest_key": f"models/{model.id}/manifest.json",
            "manifest": manifest,
            "environment_lock_key": f"models/{model.id}/env.json",
            "environment_lock": env_lock,
            "input_schema": model.input_schema,
            "output_schema": model.output_schema,
            "metrics_summary": {},
            "render_version": 7,
            "card": {
                "risk_rating": "medium",
                "summary": "M3 resolution scorer",
                "intended_uses": ["entity resolution"],
                "out_of_scope_uses": [],
                "limitations": [],
                "ethical_considerations": [],
                "owners": ["lodge"],
                "review_notes": "approved",
                "tags": ["m3"],
            },
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    version = ModelVersion(
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=model.id,
        version=1,
        state="approved",
        source_kind="managed_import",
        runtime_kind="approved_custom",
        artifact_key=f"models/{model.id}/m3.bin",
        artifact_sha256=artifact_sha,
        artifact_size_bytes=1024,
        manifest_key=f"models/{model.id}/manifest.json",
        manifest_sha256=canonical_hash(manifest),
        environment_lock_key=f"models/{model.id}/env.json",
        environment_lock_sha256=canonical_hash(env_lock),
        input_schema=model.input_schema,
        output_schema=model.output_schema,
        metrics_summary={},
        training_summary={
            "managed_registration": registration_evidence(
                spec_payload,
                source="test:managed-m3",
                model_version=1,
                channel="production",
            )
        },
        created_by=actor.id,
        approved_by=actor.id,
        approved_at=datetime.now(timezone.utc),
    )
    session.add(version)
    session.flush()
    capture_version(session, version, sources=[{"asset_kind": "model", "asset_id": str(model.id)}])
    release = ModelRelease(
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=model.id,
        model_version_id=version.id,
        channel="production",
        released_by=actor.id,
        released_at=datetime.now(timezone.utc),
    )
    session.add(release)
    session.flush()
    return model, version, release


def test_second_project_reuses_same_tenant_ready_container_and_protects_lifecycle(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    profile = ModelServingProfile(
        tenant_id=project.tenant_id,
        name=f"lodge-m3-resolver-t4-{uuid.uuid4().hex[:6]}",
        display_name="Lodge M3 resolver · Azure T4",
        provider="azure_container_apps",
        region="eastus",
        runtime_kind="lodge_m3_resolver",
        workload_profile_name="gpu-t4",
        cpu_millicores=8000,
        memory_mib=57344,
        accelerator_name="NVIDIA T4",
        accelerator_count=1,
        accelerator_memory_mib=16384,
        max_replicas=1,
        concurrent_requests=8,
        request_timeout_seconds=300,
        max_request_rows=100_000,
        max_request_bytes=104_857_600,
        cpu_rate_microusd_per_second=22,
        memory_gib_rate_microusd_per_second=3,
        gpu_rate_microusd_per_second=68,
        rate_source="configured",
        created_by=admin_user.id,
    )
    db_session.add(profile)
    db_session.flush()
    policy = ModelInferencePolicy(
        tenant_id=project.tenant_id,
        project_id=None,
        monthly_budget_microusd=100_000_000,
        per_request_limit_microusd=1_000_000,
        max_active_deployments=10,
        max_concurrent_requests=8,
        max_requests_per_minute=120,
        max_requests_per_day=10_000,
        allowed_profile_ids=[str(profile.id)],
        allowed_regions=["eastus"],
        updated_by=admin_user.id,
    )
    db_session.add(policy)
    db_session.flush()

    host_model, host_version, host_release = _seed_managed_m3_model(
        db_session, project=project, actor=admin_user
    )
    host = ModelDeployment(
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=host_model.id,
        model_version_id=host_version.id,
        model_release_id=host_release.id,
        serving_profile_id=profile.id,
        inference_policy_id=policy.id,
        channel="production",
        status="ready",
        phase="ready_scale_to_zero",
        provider="azure_container_apps",
        provider_resource_id="/subscriptions/sub/resourceGroups/rg/providers/Microsoft.App/containerApps/lodge-md-host",
        provider_app_name="lodge-md-host",
        provider_fqdn="lodge-md-host.eastus.azurecontainerapps.io",
        region="eastus",
        min_replicas=0,
        max_replicas=1,
        serving_manifest_key="models/deployments/host/manifest.json",
        serving_manifest_sha256="e" * 64,
        provisioned_at=datetime.now(timezone.utc),
        requested_by=admin_user.id,
    )
    db_session.add(host)
    db_session.flush()
    register_intent(db_session, host)

    sibling_project = Project(
        tenant_id=project.tenant_id,
        name="Sibling Project",
        owner_id=admin_user.id,
    )
    db_session.add(sibling_project)
    db_session.flush()
    consumer_model, _, _ = _seed_managed_m3_model(
        db_session, project=sibling_project, actor=admin_user
    )

    shared = create_model_deployment(
        db_session,
        model=consumer_model,
        actor_id=admin_user.id,
        body=ModelDeploymentCreate(channel="production", serving_profile_id=profile.id),
    )
    db_session.commit()

    assert shared.status == "ready"
    assert shared.phase == "ready_shared"
    assert shared.provider_resource_id is None
    assert shared.provider_app_name == host.provider_app_name
    assert shared.provider_fqdn == host.provider_fqdn
    assert shared.cost_reconciliation_status == "shared_usage"
    assert shared.progress["shared_provider_deployment_id"] == str(host.id)
    assert provider_response_identity(db_session, shared) == (host.id, host.model_version_id)

    with pytest.raises(HTTPException) as exc_info:
        dedicated_deployment_only(db_session, shared.id)
    assert exc_info.value.status_code == 409

    # Stopping the host while an active consumer still shares it is refused.
    with pytest.raises(ModelDeploymentError) as stop_host_exc:
        request_model_deployment_stop(db_session, deployment=host, actor_id=admin_user.id)
    assert stop_host_exc.value.code == "shared_deployment_in_use"
    assert stop_host_exc.value.status_code == 409

    # If the host is no longer ready, consumer inference admission is refused.
    host.status = "stopping"
    db_session.add(host)
    db_session.flush()
    with pytest.raises(ModelInferenceError) as infer_exc:
        admit_inference(
            db_session,
            deployment_id=shared.id,
            actor_id=admin_user.id,
            idempotency_key="shared-host-stopped",
            rows=[{"left_text": "Ada"}],
        )
    assert infer_exc.value.code == "deployment_not_ready"
    host.status = "ready"
    db_session.add(host)
    db_session.flush()

    # Stopping the consumer binding stops only the binding and leaves the host ready.
    request_model_deployment_stop(db_session, deployment=shared, actor_id=admin_user.id)
    db_session.commit()
    db_session.refresh(shared)
    db_session.refresh(host)
    assert shared.status == "stopped"
    assert shared.phase == "shared_binding_stopped"
    assert shared.cost_reconciliation_status == "shared_usage"
    assert host.status == "ready"

    # Once no active consumer remains, stopping the host succeeds.
    request_model_deployment_stop(db_session, deployment=host, actor_id=admin_user.id)
    db_session.commit()
    db_session.refresh(host)
    assert host.status == "stopping"


def test_cross_tenant_deployment_never_reuses_another_tenants_container(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    profile_a = ModelServingProfile(
        tenant_id=project.tenant_id,
        name=f"m3-a-{uuid.uuid4().hex[:6]}",
        display_name="M3 A",
        provider="azure_container_apps",
        region="eastus",
        runtime_kind="lodge_m3_resolver",
        workload_profile_name="gpu-t4",
        cpu_millicores=8000,
        memory_mib=57344,
        accelerator_name="NVIDIA T4",
        accelerator_count=1,
        accelerator_memory_mib=16384,
        max_replicas=1,
        concurrent_requests=8,
        request_timeout_seconds=300,
        max_request_rows=100_000,
        max_request_bytes=104_857_600,
        cpu_rate_microusd_per_second=22,
        memory_gib_rate_microusd_per_second=3,
        gpu_rate_microusd_per_second=68,
        rate_source="configured",
        created_by=admin_user.id,
    )
    db_session.add(profile_a)
    db_session.flush()
    policy_a = ModelInferencePolicy(
        tenant_id=project.tenant_id,
        project_id=None,
        monthly_budget_microusd=100_000_000,
        per_request_limit_microusd=1_000_000,
        max_active_deployments=10,
        max_concurrent_requests=8,
        max_requests_per_minute=120,
        max_requests_per_day=10_000,
        allowed_profile_ids=[str(profile_a.id)],
        allowed_regions=["eastus"],
        updated_by=admin_user.id,
    )
    db_session.add(policy_a)
    db_session.flush()
    model_a, ver_a, rel_a = _seed_managed_m3_model(db_session, project=project, actor=admin_user)
    host_a = ModelDeployment(
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=model_a.id,
        model_version_id=ver_a.id,
        model_release_id=rel_a.id,
        serving_profile_id=profile_a.id,
        inference_policy_id=policy_a.id,
        channel="production",
        status="ready",
        phase="ready_scale_to_zero",
        provider="azure_container_apps",
        provider_resource_id="/subscriptions/sub/resourceGroups/rg/providers/Microsoft.App/containerApps/lodge-md-a",
        provider_app_name="lodge-md-a",
        provider_fqdn="lodge-md-a.eastus.azurecontainerapps.io",
        region="eastus",
        min_replicas=0,
        max_replicas=1,
        serving_manifest_key="models/deployments/a/manifest.json",
        serving_manifest_sha256="f" * 64,
        provisioned_at=datetime.now(timezone.utc),
        requested_by=admin_user.id,
    )
    db_session.add(host_a)
    db_session.flush()

    other_tenant = Tenant(
        name=f"Other Org {uuid.uuid4().hex[:6]}",
        slug=f"other-{uuid.uuid4().hex[:6]}",
    )
    db_session.add(other_tenant)
    db_session.flush()
    other_project = Project(
        tenant_id=other_tenant.id,
        name="Other Tenant Project",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.flush()
    model_b, ver_b, _ = _seed_managed_m3_model(db_session, project=other_project, actor=admin_user)

    from backend.modules.modeling.shared_compute import find_reusable_tenant_deployment

    found = find_reusable_tenant_deployment(
        db_session,
        model=model_b,
        version=ver_b,
        profile=profile_a,
        runtime_key="lodge_m3_resolver",
    )
    assert found is None
