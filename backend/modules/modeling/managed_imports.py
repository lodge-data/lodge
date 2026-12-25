"""Governed registration for immutable Lodge-managed platform models."""

from __future__ import annotations

import uuid
from typing import Any, Literal, TypedDict

from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.base import utcnow
from backend.models.modeling.cards import ModelCardRevision
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelRelease,
    ModelVersion,
    ModelVersionSource,
    ModelVersionState,
)
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferencePolicy,
    ModelServingProfile,
)
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.modeling.card_contracts import ModelCardWrite
from backend.modules.modeling.cards import create_model_card_revision
from backend.modules.modeling.deployments import create_model_deployment
from backend.modules.modeling.managed_specs import (
    ManagedModelImport as ManagedModelImport,
)
from backend.modules.modeling.managed_specs import (
    canonical_hash as _canonical_hash,
)
from backend.modules.modeling.managed_specs import (
    registration_evidence,
)
from backend.modules.modeling.runtime_resolution import set_runtime_defaults
from backend.modules.modeling.serving_contracts import ModelDeploymentCreate


class _ManagedServingProfile(TypedDict):
    name: str
    display_name: str
    runtime_kind: Literal["lodge_m1_extractor", "lodge_m2_encoder", "lodge_m3_resolver"]
    region: str
    workload_profile_name: str
    cpu_millicores: int
    memory_mib: int
    concurrent_requests: int
    accelerator_name: str | None
    accelerator_count: int
    accelerator_memory_mib: int
    gpu_rate_microusd_per_second: int


def _managed_profile(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    role: str,
) -> ModelServingProfile:
    profiles: dict[str, _ManagedServingProfile] = {
        "entity_extractor": {
            "name": "lodge-m1-extractor-t4",
            "display_name": "Lodge M1 extractor · Azure T4",
            "runtime_kind": "lodge_m1_extractor",
            "region": "eastus",
            "workload_profile_name": "gpu-t4",
            "cpu_millicores": 8000,
            "memory_mib": 57344,
            "concurrent_requests": 1,
            "accelerator_name": "NVIDIA T4",
            "accelerator_count": 1,
            "accelerator_memory_mib": 16_384,
            "gpu_rate_microusd_per_second": (
                settings.model_serving_m3_rate_microusd_per_gpu_second
            ),
        },
        "entity_encoder": {
            "name": "lodge-m2-encoder-cpu",
            "display_name": "Lodge M2 encoder · Azure CPU",
            "runtime_kind": "lodge_m2_encoder",
            "region": "centralus",
            "workload_profile_name": "Consumption",
            "cpu_millicores": 4000,
            "memory_mib": 8192,
            "concurrent_requests": 4,
            "accelerator_name": None,
            "accelerator_count": 0,
            "accelerator_memory_mib": 0,
            "gpu_rate_microusd_per_second": 0,
        },
        "resolution_scorer": {
            "name": "lodge-m3-resolver-t4",
            "display_name": "Lodge M3 resolver · Azure T4",
            "runtime_kind": "lodge_m3_resolver",
            "region": "eastus",
            "workload_profile_name": "gpu-t4",
            "cpu_millicores": 8000,
            "memory_mib": 57344,
            "concurrent_requests": 8,
            "accelerator_name": "NVIDIA T4",
            "accelerator_count": 1,
            "accelerator_memory_mib": 16_384,
            "gpu_rate_microusd_per_second": (
                settings.model_serving_m3_rate_microusd_per_gpu_second
            ),
        },
    }
    config = profiles[role]
    name = config["name"]
    profile = session.exec(
        select(ModelServingProfile).where(
            ModelServingProfile.tenant_id == tenant_id,
            ModelServingProfile.name == name,
        )
    ).one_or_none()
    if profile is not None:
        immutable = {
            "provider": "azure_container_apps",
            "region": config["region"],
            "runtime_kind": config["runtime_kind"],
            "workload_profile_name": config["workload_profile_name"],
            "cpu_millicores": config["cpu_millicores"],
            "memory_mib": config["memory_mib"],
        }
        if role == "entity_extractor":
            immutable["max_request_rows"] = 1
        mismatches = [key for key, value in immutable.items() if getattr(profile, key) != value]
        if mismatches:
            raise ValueError(
                f"managed serving profile {name} conflicts on: {', '.join(sorted(mismatches))}"
            )
        profile.cpu_rate_microusd_per_second = (
            settings.model_serving_cpu_rate_microusd_per_vcpu_second
        )
        profile.memory_gib_rate_microusd_per_second = (
            settings.model_serving_memory_rate_microusd_per_gib_second
        )
        profile.gpu_rate_microusd_per_second = config["gpu_rate_microusd_per_second"]
        profile.accelerator_name = config["accelerator_name"]
        profile.accelerator_count = config["accelerator_count"]
        profile.accelerator_memory_mib = config["accelerator_memory_mib"]
        profile.rate_source = settings.model_serving_rate_source
        profile.rate_updated_at = utcnow()
        session.add(profile)
        return profile
    profile = ModelServingProfile(
        tenant_id=tenant_id,
        name=name,
        display_name=config["display_name"],
        provider="azure_container_apps",
        region=config["region"],
        runtime_kind=config["runtime_kind"],
        workload_profile_name=config["workload_profile_name"],
        cpu_millicores=config["cpu_millicores"],
        memory_mib=config["memory_mib"],
        accelerator_name=config["accelerator_name"],
        accelerator_count=config["accelerator_count"],
        accelerator_memory_mib=config["accelerator_memory_mib"],
        max_replicas=1,
        concurrent_requests=config["concurrent_requests"],
        request_timeout_seconds=300,
        max_request_rows=1 if role == "entity_extractor" else 100_000,
        max_request_bytes=104_857_600,
        cpu_rate_microusd_per_second=(settings.model_serving_cpu_rate_microusd_per_vcpu_second),
        memory_gib_rate_microusd_per_second=(
            settings.model_serving_memory_rate_microusd_per_gib_second
        ),
        gpu_rate_microusd_per_second=config["gpu_rate_microusd_per_second"],
        rate_source=settings.model_serving_rate_source,
        rate_updated_at=utcnow(),
        created_by=actor_id,
    )
    session.add(profile)
    session.flush()
    return profile


def _inference_policy(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    profile: ModelServingProfile,
) -> ModelInferencePolicy:
    policy = session.exec(
        select(ModelInferencePolicy).where(
            ModelInferencePolicy.tenant_id == tenant_id,
            ModelInferencePolicy.project_id == project_id,
        )
    ).one_or_none()
    if policy is not None:
        allowed = {str(item) for item in policy.allowed_profile_ids}
        policy.allowed_profile_ids = sorted(allowed | {str(profile.id)})
        policy.allowed_regions = sorted(
            {str(region).lower() for region in policy.allowed_regions} | {profile.region.lower()}
        )
        policy.updated_by = actor_id
        policy.updated_at = utcnow()
        return policy
    tenant_policy = session.exec(
        select(ModelInferencePolicy).where(
            ModelInferencePolicy.tenant_id == tenant_id,
            col(ModelInferencePolicy.project_id).is_(None),
            ModelInferencePolicy.enabled,
        )
    ).one_or_none()
    if tenant_policy is not None:
        # Preserve the tenant-wide quota and spending cap. Deployment admission
        # checks its profile and region without silently expanding either.
        return tenant_policy
    policy = ModelInferencePolicy(
        tenant_id=tenant_id,
        project_id=project_id,
        monthly_budget_microusd=0,
        per_request_limit_microusd=0,
        max_active_deployments=10,
        max_concurrent_requests=32,
        max_requests_per_minute=10_000,
        max_requests_per_day=1_000_000,
        allowed_profile_ids=[str(profile.id)],
        allowed_regions=[profile.region.lower()],
        updated_by=actor_id,
    )
    session.add(policy)
    session.flush()
    return policy


def import_managed_model(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    spec: ManagedModelImport,
) -> ModelAsset:
    """Register and queue one certified platform artifact, idempotently."""
    existing = session.exec(
        select(ModelAsset).where(
            ModelAsset.tenant_id == tenant_id,
            ModelAsset.project_id == project_id,
            main_owned_clause(ModelAsset),
            ModelAsset.name == spec.name,
            col(ModelAsset.archived_at).is_(None),
        )
    ).one_or_none()
    if existing is not None:
        version = session.exec(
            select(ModelVersion).where(
                ModelVersion.model_id == existing.id,
                ModelVersion.version == spec.version,
                main_owned_clause(ModelVersion),
            )
        ).one_or_none()
        if version is None or version.artifact_sha256 != spec.artifact_sha256:
            raise ValueError("model name/version already exists with different content")
        release = session.exec(
            select(ModelRelease).where(
                ModelRelease.model_id == existing.id,
                ModelRelease.model_version_id == version.id,
                ModelRelease.channel == "production",
                col(ModelRelease.superseded_at).is_(None),
                main_owned_clause(ModelRelease),
            )
        ).one_or_none()
        if release is None:
            raise ValueError("managed model exists without its active production release")
        profile = _managed_profile(session, tenant_id=tenant_id, actor_id=actor_id, role=spec.role)
        _inference_policy(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            actor_id=actor_id,
            profile=profile,
        )
        set_runtime_defaults(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            model_id=existing.id,
            compute_profile_id=None,
            serving_profile_id=profile.id,
            actor_id=actor_id,
        )
        deployment = session.exec(
            select(ModelDeployment).where(
                ModelDeployment.model_release_id == release.id,
                ModelDeployment.serving_profile_id == profile.id,
                col(ModelDeployment.status).in_(["queued", "provisioning", "ready"]),
                main_owned_clause(ModelDeployment),
            )
        ).first()
        if deployment is None:
            create_model_deployment(
                session,
                model=existing,
                actor_id=actor_id,
                body=ModelDeploymentCreate(channel="production"),
            )
        card = session.exec(
            select(ModelCardRevision).where(
                ModelCardRevision.model_version_id == version.id,
                ModelCardRevision.review_status == "approved",
                main_owned_clause(ModelCardRevision),
            )
        ).first()
        if card is None:
            create_model_card_revision(
                session,
                model=existing,
                actor_id=actor_id,
                body=ModelCardWrite(
                    model_version_id=version.id,
                    review_status="approved",
                    **spec.card.model_dump(),
                ),
            )
        return existing

    models = session.exec(
        select(ModelAsset)
        .where(
            ModelAsset.tenant_id == tenant_id,
            ModelAsset.project_id == project_id,
            branch_scope_clause(ModelAsset),
            col(ModelAsset.archived_at).is_(None),
        )
        .order_by(col(ModelAsset.id))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    for candidate in models:
        release_policy = dict(candidate.release_policy or {})
        role_policy = release_policy.get(spec.role)
        if not isinstance(role_policy, dict) or role_policy.get("default") is not True:
            continue
        release_policy[spec.role] = {**role_policy, "default": False}
        candidate.release_policy = release_policy
        candidate.config_version += 1
        candidate.updated_by = actor_id
        candidate.updated_at = utcnow()

    policy_key = spec.role
    policy_value: dict[str, Any] = {
        "enabled": True,
        "default": True,
        "served_model_id": spec.served_model_id,
        "channel": "production",
    }
    if spec.render_version is not None:
        policy_value["render_version"] = spec.render_version
    model = ModelAsset(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=None,
        name=spec.name,
        description=spec.description,
        task_type="classification",
        target_column={
            "entity_extractor": "extraction",
            "entity_encoder": "embedding",
            "resolution_scorer": "resolution_outcome",
        }[spec.role],
        entity_key_column=None,
        event_time_column=None,
        input_schema=spec.input_schema,
        output_schema=spec.output_schema,
        training_spec={
            "kind": "lodge_managed_import",
            "served_model_id": spec.served_model_id,
            "manifest": spec.manifest,
            "environment_lock": spec.environment_lock,
            "runtime_identity_sha256": spec.runtime_identity_sha256,
        },
        release_policy={policy_key: policy_value},
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(model)
    session.flush()
    now = utcnow()
    version = ModelVersion(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=None,
        model_id=model.id,
        version=spec.version,
        state=ModelVersionState.APPROVED.value,
        runtime_kind="approved_custom",
        source_kind=ModelVersionSource.MANAGED_IMPORT.value,
        training_run_id=None,
        artifact_key=spec.artifact_key,
        artifact_sha256=spec.artifact_sha256,
        artifact_size_bytes=spec.artifact_size_bytes,
        manifest_key=spec.manifest_key,
        manifest_sha256=_canonical_hash(spec.manifest),
        environment_lock_key=spec.environment_lock_key,
        environment_lock_sha256=_canonical_hash(spec.environment_lock),
        input_schema=spec.input_schema,
        output_schema=spec.output_schema,
        metrics_summary=spec.metrics_summary,
        training_summary={
            "managed_registration": registration_evidence(
                spec.model_dump_json().encode(),
                source="managed_model_import",
                model_version=spec.version,
                channel="production",
            )
        },
        created_by=actor_id,
        approved_by=actor_id,
        approved_at=now,
    )
    session.add(version)
    session.flush()
    from backend.modules.modeling.snapshot_access import capture_version

    capture_version(session, version, sources=[{"asset_kind": "model", "asset_id": str(model.id)}])
    release = ModelRelease(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=None,
        model_id=model.id,
        model_version_id=version.id,
        channel="production",
        released_by=actor_id,
        released_at=now,
    )
    session.add(release)
    session.flush()
    profile = _managed_profile(session, tenant_id=tenant_id, actor_id=actor_id, role=spec.role)
    _inference_policy(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        actor_id=actor_id,
        profile=profile,
    )
    set_runtime_defaults(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        model_id=model.id,
        compute_profile_id=None,
        serving_profile_id=profile.id,
        actor_id=actor_id,
    )
    deployment = create_model_deployment(
        session,
        model=model,
        actor_id=actor_id,
        body=ModelDeploymentCreate(channel="production"),
    )
    create_model_card_revision(
        session,
        model=model,
        actor_id=actor_id,
        body=ModelCardWrite(
            model_version_id=version.id,
            review_status="approved",
            **spec.card.model_dump(),
        ),
    )
    publish_and_persist(
        session,
        build_domain_event(
            "model.managed_import.completed",
            actor_id=actor_id,
            asset_kind="model",
            asset_id=model.id,
            project_id=project_id,
            tenant_id=tenant_id,
            payload={
                "model_version_id": str(version.id),
                "model_release_id": str(release.id),
                "deployment_id": str(deployment.id),
                "artifact_sha256": spec.artifact_sha256,
                "served_model_id": spec.served_model_id,
            },
        ),
    )
    return model


__all__ = ["ManagedModelImport", "import_managed_model"]
