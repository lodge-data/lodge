"""Give a copied model the compute its template model runs on, under a small cap.

A copied ``model_predict`` step runs on Lodge's Azure ML, and a new
organization has no compute profile, policy or runtime default, so every run
would be refused. The copy therefore gives the organization:

- a copy of the compute profile the template's model runs on (same instance,
  region, environment and runner), created once per organization;
- an organization-wide compute policy capped at
  ``settings.self_serve_model_compute_monthly_budget_microusd`` a month and
  ``settings.self_serve_model_compute_per_run_limit_microusd`` a run, one run
  at a time, unless the organization already has one, which is only widened
  to allow the profile;
- the profile as the copied model's runtime default.

Every run is also metered to the organization as compute
(``backend.modules.modeling.run_metering``). A template model that runs on a
self-hosted machine refuses the copy: a copy cannot reach that machine.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session, select

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelComputePolicy,
    ModelComputeProfile,
)
from backend.models.projects.projects import Project
from backend.modules.modeling.run_metering import is_metered
from backend.modules.modeling.runtime_resolution import (
    RuntimeCatalogError,
    resolve_compute_profile,
    set_runtime_defaults,
)
from backend.modules.projects.definition_copy.errors import DefinitionCopyError

#: Profile fields that describe the hardware and runner, copied as they are.
_PROFILE_FIELDS = (
    "name",
    "display_name",
    "provider",
    "region",
    "instance_type",
    "quota_name",
    "cores_per_instance",
    "tier",
    "gpu_count_per_instance",
    "max_instances",
    "max_runtime_seconds",
    "hourly_rate_microusd",
    "environment_id",
    "code_id",
    "runner_kind",
    "runner_module",
)


def provision_model_compute(
    session: Session,
    *,
    template_model_id: uuid.UUID,
    copied_model_id: uuid.UUID,
    source: Project,
    target: Project,
    actor_id: uuid.UUID,
) -> None:
    """Make the copied model runnable on the template model's compute, capped."""
    template_profile = _template_profile(session, template_model_id, source)
    with tenant_scope(target.tenant_id):
        profile = _target_profile(session, template_profile, target, actor_id)
        _allow_profile(session, profile, target, actor_id)
        try:
            set_runtime_defaults(
                session,
                tenant_id=target.tenant_id,
                project_id=target.id,
                model_id=copied_model_id,
                compute_profile_id=profile.id,
                serving_profile_id=None,
                actor_id=actor_id,
            )
        except RuntimeCatalogError as exc:
            raise DefinitionCopyError(f"The copied model cannot run: {exc.message}") from exc


def _template_profile(
    session: Session, template_model_id: uuid.UUID, source: Project
) -> ModelComputeProfile:
    with tenant_scope(source.tenant_id):
        model = session.get(ModelAsset, template_model_id)
        if model is None:
            raise LookupError(f"Template model {template_model_id} no longer exists.")
        try:
            selection = resolve_compute_profile(session, model=model, override=None)
        except RuntimeCatalogError as exc:
            raise DefinitionCopyError(
                f"Model {model.name!r} has no compute to run on in the template: {exc.message}"
            ) from exc
        profile = session.get(ModelComputeProfile, selection.profile_id)
    if profile is None or not profile.enabled:
        raise DefinitionCopyError(f"Model {model.name!r} runs on a compute profile that is off.")
    if not is_metered(profile):
        raise DefinitionCopyError(
            f"Model {model.name!r} runs on a self-hosted machine, which a copy cannot reach."
        )
    return profile


def _target_profile(
    session: Session, template: ModelComputeProfile, target: Project, actor_id: uuid.UUID
) -> ModelComputeProfile:
    existing = session.exec(
        select(ModelComputeProfile).where(
            ModelComputeProfile.tenant_id == target.tenant_id,
            ModelComputeProfile.name == template.name,
        )
    ).one_or_none()
    if existing is not None:
        return existing
    profile = ModelComputeProfile(
        tenant_id=target.tenant_id,
        created_by=actor_id,
        enabled=True,
        **{field: getattr(template, field) for field in _PROFILE_FIELDS},
    )
    session.add(profile)
    session.flush()
    return profile


def _allow_profile(
    session: Session, profile: ModelComputeProfile, target: Project, actor_id: uuid.UUID
) -> None:
    policy = session.exec(
        select(ModelComputePolicy).where(
            ModelComputePolicy.tenant_id == target.tenant_id,
            ModelComputePolicy.project_id.is_(None),  # type: ignore[union-attr]
        )
    ).one_or_none()
    if policy is None:
        policy = ModelComputePolicy(
            tenant_id=target.tenant_id,
            project_id=None,
            monthly_budget_microusd=settings.self_serve_model_compute_monthly_budget_microusd,
            per_run_limit_microusd=settings.self_serve_model_compute_per_run_limit_microusd,
            max_concurrent_runs=1,
            max_concurrent_gpu_runs=0,
            allowed_profile_ids=[],
            allowed_regions=[],
            enabled=True,
            updated_by=actor_id,
        )
    if str(profile.id) not in policy.allowed_profile_ids:
        policy.allowed_profile_ids = [*policy.allowed_profile_ids, str(profile.id)]
    if profile.region.lower() not in policy.allowed_regions:
        policy.allowed_regions = [*policy.allowed_regions, profile.region.lower()]
    session.add(policy)
    session.flush()


__all__ = ["provision_model_compute"]
