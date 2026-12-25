"""Present job and online inference profiles as one governed runtime library."""

from __future__ import annotations

import re

from sqlmodel import Session, col, select

from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelComputeProfile,
    ModelRelease,
    ModelVersion,
)
from backend.modules.modeling.capacity import ComputeCapacityUnavailable, read_compute_capacity
from backend.modules.modeling.runtime_compatibility import compute_runtime_compatibility
from backend.modules.modeling.runtime_contracts import (
    ModelRuntimeCatalogRead,
    ModelRuntimeDefaultsRead,
    ModelRuntimeOptionRead,
)
from backend.modules.modeling.runtime_resolution import resolve_runtime_defaults
from backend.modules.modeling.serving_capacity import (
    ServingCapacityUnavailable,
    read_serving_capacity,
)
from backend.modules.modeling.serving_runtimes import ServingRuntimeError, runtime_for_model


def _accelerator_from_sku(instance_type: str, count: int) -> tuple[str | None, int]:
    normalized = instance_type.upper()
    for token, label, memory in (
        ("A100", "NVIDIA A100", 81_920),
        ("H100", "NVIDIA H100", 81_920),
        ("T4", "NVIDIA T4", 16_384),
        ("V100", "NVIDIA V100", 16_384),
        ("K80", "NVIDIA K80", 12_288),
    ):
        if token in normalized:
            return label, memory
    if count:
        match = re.search(r"NC(\d+)", normalized)
        return (f"Azure GPU ({match.group(0)})" if match else "Azure GPU"), 0
    return None, 0


def _serving_hourly_rate(
    *,
    cpu_rate: int,
    cpu_millicores: int,
    memory_rate: int,
    memory_mib: int,
    gpu_rate: int,
    accelerator_count: int,
) -> int | None:
    per_second = (
        cpu_rate * cpu_millicores / 1000
        + memory_rate * memory_mib / 1024
        + gpu_rate * accelerator_count
    )
    return round(per_second * 3600) if per_second > 0 else None


def _released_runtime(session: Session, model: ModelAsset):
    release = session.exec(
        select(ModelRelease)
        .where(ModelRelease.model_id == model.id, col(ModelRelease.superseded_at).is_(None))
        .order_by(col(ModelRelease.released_at).desc())
    ).first()
    if release is None:
        return None, "Release a model version before choosing an online runtime"
    version = session.get(ModelVersion, release.model_version_id)
    if version is None:
        return None, "The active release no longer references a model version"
    try:
        return runtime_for_model(model, version), None
    except ServingRuntimeError as exc:
        return None, str(exc)


def read_runtime_catalog(session: Session, *, model: ModelAsset) -> ModelRuntimeCatalogRead:
    defaults = resolve_runtime_defaults(session, model=model)
    try:
        compute_profiles = read_compute_capacity(
            session, tenant_id=model.tenant_id, project_id=model.project_id
        ).profiles
    except ComputeCapacityUnavailable:
        compute_profiles = []
    try:
        serving_profiles = read_serving_capacity(
            session, tenant_id=model.tenant_id, project_id=model.project_id
        ).profiles
    except ServingCapacityUnavailable:
        serving_profiles = []
    options: list[ModelRuntimeOptionRead] = []
    for compute_profile in compute_profiles:
        persisted = session.get(ModelComputeProfile, compute_profile.id)
        compatibility = (
            compute_runtime_compatibility(model, persisted) if persisted is not None else None
        )
        accelerator, accelerator_memory = _accelerator_from_sku(
            compute_profile.instance_type, compute_profile.gpu_count_per_instance
        )
        options.append(
            ModelRuntimeOptionRead(
                id=compute_profile.id,
                workload="job",
                display_name=compute_profile.display_name,
                provider=compute_profile.provider,
                region=compute_profile.region,
                hardware_name=compute_profile.instance_type,
                accelerator_name=accelerator,
                accelerator_count=compute_profile.gpu_count_per_instance,
                accelerator_memory_mib=accelerator_memory,
                cpu_cores=float(compute_profile.cores_per_instance),
                memory_mib=None,
                pricing_unit="instance_hour",
                estimated_hourly_rate_microusd=compute_profile.hourly_rate_microusd or None,
                rate_source=(
                    "tenant configured estimate"
                    if compute_profile.hourly_rate_microusd > 0
                    else None
                ),
                rate_updated_at=persisted.updated_at if persisted else None,
                availability="checked_at_launch",
                availability_detail="Azure regional quota and capacity are checked before launch",
                compatible=compatibility.compatible if compatibility else False,
                compatibility_detail=(
                    compatibility.detail if compatibility else "Runtime profile no longer exists"
                ),
                default_scope=(
                    defaults.compute_scope
                    if defaults.compute_profile_id == compute_profile.id
                    else None
                ),
            )
        )
    runtime, runtime_error = _released_runtime(session, model)
    for serving_profile in serving_profiles:
        compatible = runtime is not None and serving_profile.runtime_kind == runtime.key
        options.append(
            ModelRuntimeOptionRead(
                id=serving_profile.id,
                workload="online_inference",
                display_name=serving_profile.display_name,
                provider=serving_profile.provider,
                region=serving_profile.region,
                hardware_name=serving_profile.workload_profile_name,
                accelerator_name=serving_profile.accelerator_name,
                accelerator_count=serving_profile.accelerator_count,
                accelerator_memory_mib=serving_profile.accelerator_memory_mib,
                cpu_cores=serving_profile.cpu_millicores / 1000,
                memory_mib=serving_profile.memory_mib,
                pricing_unit="active_replica_hour",
                estimated_hourly_rate_microusd=_serving_hourly_rate(
                    cpu_rate=serving_profile.cpu_rate_microusd_per_second,
                    cpu_millicores=serving_profile.cpu_millicores,
                    memory_rate=serving_profile.memory_gib_rate_microusd_per_second,
                    memory_mib=serving_profile.memory_mib,
                    gpu_rate=serving_profile.gpu_rate_microusd_per_second,
                    accelerator_count=serving_profile.accelerator_count,
                ),
                rate_source=serving_profile.rate_source,
                rate_updated_at=serving_profile.rate_updated_at,
                availability="available",
                availability_detail=(
                    "Scale-to-zero runtime; provider capacity is confirmed while provisioning"
                ),
                compatible=compatible,
                compatibility_detail=(
                    "Compatible with this model"
                    if compatible
                    else runtime_error
                    or f"Requires the {serving_profile.runtime_kind} model runtime"
                ),
                default_scope=(
                    defaults.serving_scope
                    if defaults.serving_profile_id == serving_profile.id
                    else None
                ),
            )
        )
    return ModelRuntimeCatalogRead(
        defaults=ModelRuntimeDefaultsRead(**defaults.__dict__), runtimes=options
    )


__all__ = ["read_runtime_catalog"]
