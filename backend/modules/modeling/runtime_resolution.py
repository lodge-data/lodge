"""Resolve and update the model runtime default hierarchy."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlmodel import Session, col, select

from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelComputePolicy,
    ModelComputeProfile,
    ModelRelease,
    ModelVersion,
)
from backend.models.modeling.runtime_preferences import ModelRuntimePreference
from backend.models.modeling.serving import (
    ModelInferencePolicy,
    ModelServingProfile,
)
from backend.modules.modeling.runtime_compatibility import compute_runtime_compatibility
from backend.modules.modeling.serving_runtimes import ServingRuntimeError, runtime_for_model

RuntimeScope = Literal["model", "project", "tenant"]


class RuntimeCatalogError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class ResolvedRuntimeDefaults:
    compute_profile_id: uuid.UUID | None
    compute_scope: RuntimeScope | None
    serving_profile_id: uuid.UUID | None
    serving_scope: RuntimeScope | None


@dataclass(frozen=True)
class ResolvedRuntimeSelection:
    profile_id: uuid.UUID
    source: Literal["override", "model", "project", "tenant"]


def _preference(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    model_id: uuid.UUID | None,
    enabled_only: bool = True,
) -> ModelRuntimePreference | None:
    query = select(ModelRuntimePreference).where(
        ModelRuntimePreference.tenant_id == tenant_id,
        (
            ModelRuntimePreference.project_id == project_id
            if project_id is not None
            else col(ModelRuntimePreference.project_id).is_(None)
        ),
        (
            ModelRuntimePreference.model_id == model_id
            if model_id is not None
            else col(ModelRuntimePreference.model_id).is_(None)
        ),
    )
    if enabled_only:
        query = query.where(ModelRuntimePreference.enabled)
    return session.exec(query).one_or_none()


def resolve_runtime_defaults(
    session: Session,
    *,
    model: ModelAsset,
) -> ResolvedRuntimeDefaults:
    rows: tuple[tuple[RuntimeScope, ModelRuntimePreference | None], ...] = (
        (
            "model",
            _preference(
                session, tenant_id=model.tenant_id, project_id=model.project_id, model_id=model.id
            ),
        ),
        (
            "project",
            _preference(
                session, tenant_id=model.tenant_id, project_id=model.project_id, model_id=None
            ),
        ),
        ("tenant", _preference(session, tenant_id=model.tenant_id, project_id=None, model_id=None)),
    )
    compute_id = serving_id = None
    compute_scope = serving_scope = None
    for scope, preference in rows:
        if preference is None:
            continue
        if compute_id is None and preference.compute_profile_id is not None:
            compute_id, compute_scope = preference.compute_profile_id, scope
        if serving_id is None and preference.serving_profile_id is not None:
            serving_id, serving_scope = preference.serving_profile_id, scope
    return ResolvedRuntimeDefaults(compute_id, compute_scope, serving_id, serving_scope)


def resolve_compute_profile(
    session: Session, *, model: ModelAsset, override: uuid.UUID | None
) -> ResolvedRuntimeSelection:
    if override is not None:
        return ResolvedRuntimeSelection(override, "override")
    defaults = resolve_runtime_defaults(session, model=model)
    profile_id = defaults.compute_profile_id
    if profile_id is None:
        raise RuntimeCatalogError(
            "compute_runtime_missing",
            "No training or batch runtime is selected and no model, project, "
            "or tenant default exists",
        )
    assert defaults.compute_scope is not None
    return ResolvedRuntimeSelection(profile_id, defaults.compute_scope)


def resolve_serving_profile(
    session: Session, *, model: ModelAsset, override: uuid.UUID | None
) -> ResolvedRuntimeSelection:
    if override is not None:
        return ResolvedRuntimeSelection(override, "override")
    defaults = resolve_runtime_defaults(session, model=model)
    profile_id = defaults.serving_profile_id
    if profile_id is None:
        raise RuntimeCatalogError(
            "serving_runtime_missing",
            "No online inference runtime is selected and no model, project, "
            "or tenant default exists",
        )
    assert defaults.serving_scope is not None
    return ResolvedRuntimeSelection(profile_id, defaults.serving_scope)


def _allowed_profile_ids(
    session: Session,
    *,
    policy_type: type[ModelComputePolicy] | type[ModelInferencePolicy],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> set[uuid.UUID]:
    if policy_type is ModelComputePolicy:
        common = [ModelComputePolicy.tenant_id == tenant_id, ModelComputePolicy.enabled]
        policy: ModelComputePolicy | ModelInferencePolicy | None = session.exec(
            select(ModelComputePolicy).where(*common, ModelComputePolicy.project_id == project_id)
        ).one_or_none()
        if policy is None:
            policy = session.exec(
                select(ModelComputePolicy).where(
                    *common, col(ModelComputePolicy.project_id).is_(None)
                )
            ).one_or_none()
    else:
        serving_common = [
            ModelInferencePolicy.tenant_id == tenant_id,
            ModelInferencePolicy.enabled,
        ]
        policy = session.exec(
            select(ModelInferencePolicy).where(
                *serving_common, ModelInferencePolicy.project_id == project_id
            )
        ).one_or_none()
        if policy is None:
            policy = session.exec(
                select(ModelInferencePolicy).where(
                    *serving_common, col(ModelInferencePolicy.project_id).is_(None)
                )
            ).one_or_none()
    if policy is None:
        return set()
    try:
        return {uuid.UUID(value) for value in policy.allowed_profile_ids}
    except ValueError as exc:
        raise RuntimeCatalogError(
            "runtime_policy_invalid",
            "The active model runtime policy contains an invalid profile identifier",
        ) from exc


def _validate_model_compatibility(
    session: Session,
    *,
    model: ModelAsset,
    compute_profile: ModelComputeProfile | None,
    serving_profile: ModelServingProfile | None,
) -> None:
    if compute_profile is not None:
        result = compute_runtime_compatibility(model, compute_profile)
        if not result.compatible:
            raise RuntimeCatalogError(result.code, result.detail)
    if serving_profile is None:
        return
    release = session.exec(
        select(ModelRelease)
        .where(
            ModelRelease.model_id == model.id,
            col(ModelRelease.superseded_at).is_(None),
        )
        .order_by(col(ModelRelease.released_at).desc())
    ).first()
    version = session.get(ModelVersion, release.model_version_id) if release else None
    if version is None:
        raise RuntimeCatalogError(
            "model_release_missing",
            "Release a model version before selecting its online inference runtime",
        )
    try:
        runtime = runtime_for_model(model, version)
    except ServingRuntimeError as exc:
        raise RuntimeCatalogError("serving_runtime_unsupported", str(exc)) from exc
    if serving_profile.runtime_kind != runtime.key:
        raise RuntimeCatalogError(
            "serving_profile_runtime_mismatch",
            "The selected online runtime is incompatible with this model",
        )
    if runtime.uses_gpu_environment and serving_profile.accelerator_count < 1:
        raise RuntimeCatalogError(
            "serving_profile_accelerator_missing",
            "This model requires an online runtime with at least one GPU",
        )


def set_runtime_defaults(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    model_id: uuid.UUID | None,
    compute_profile_id: uuid.UUID | None,
    serving_profile_id: uuid.UUID | None,
    actor_id: uuid.UUID,
) -> ModelRuntimePreference:
    if model_id is not None and project_id is None:
        raise RuntimeCatalogError("runtime_scope_invalid", "Model defaults require a project")
    compute_profile = (
        session.get(ModelComputeProfile, compute_profile_id) if compute_profile_id else None
    )
    serving_profile = (
        session.get(ModelServingProfile, serving_profile_id) if serving_profile_id else None
    )
    for profile_type, profile, policy_type, label in (
        ("compute", compute_profile, ModelComputePolicy, "Training runtime"),
        ("serving", serving_profile, ModelInferencePolicy, "Inference runtime"),
    ):
        if profile is None:
            if (compute_profile_id if profile_type == "compute" else serving_profile_id) is None:
                continue
            raise RuntimeCatalogError(
                f"{profile_type}_runtime_not_found", f"{label} not found", status_code=404
            )
        if not profile.enabled or profile.tenant_id != tenant_id:
            raise RuntimeCatalogError(
                f"{profile_type}_runtime_not_found", f"{label} not found", status_code=404
            )
        if project_id is not None:
            if profile.id not in _allowed_profile_ids(
                session,
                policy_type=policy_type,
                tenant_id=tenant_id,
                project_id=project_id,
            ):
                raise RuntimeCatalogError(
                    f"{profile_type}_runtime_forbidden",
                    f"{label} is not allowed by the active project policy",
                    status_code=403,
                )
    if model_id is not None:
        model = session.get(ModelAsset, model_id)
        if model is None or model.project_id != project_id or model.tenant_id != tenant_id:
            raise RuntimeCatalogError("model_not_found", "Model not found", status_code=404)
        _validate_model_compatibility(
            session,
            model=model,
            compute_profile=compute_profile,
            serving_profile=serving_profile,
        )
    preference = _preference(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        model_id=model_id,
        enabled_only=False,
    )
    if preference is None:
        preference = ModelRuntimePreference(
            tenant_id=tenant_id,
            project_id=project_id,
            model_id=model_id,
            compute_profile_id=compute_profile_id,
            serving_profile_id=serving_profile_id,
            updated_by=actor_id,
        )
    else:
        if compute_profile_id is not None:
            preference.compute_profile_id = compute_profile_id
        if serving_profile_id is not None:
            preference.serving_profile_id = serving_profile_id
        preference.updated_by = actor_id
        preference.enabled = True
    session.add(preference)
    session.flush()
    return preference


__all__ = [
    "ResolvedRuntimeDefaults",
    "ResolvedRuntimeSelection",
    "RuntimeCatalogError",
    "resolve_compute_profile",
    "resolve_runtime_defaults",
    "resolve_serving_profile",
    "set_runtime_defaults",
]
