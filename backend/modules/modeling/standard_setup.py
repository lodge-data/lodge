"""Tenant-admin setup of published standard-model serving profiles."""

import uuid

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.models.modeling.lifecycle import ModelComputePolicy
from backend.models.modeling.serving import ModelInferencePolicy, ModelServingProfile
from backend.models.tenants.tenants import Tenant
from backend.modules.modeling.managed_specs import canonical_hash
from backend.modules.modeling.publication_access import publication_available
from backend.modules.modeling.publication_profiles import PROFILE_FIELDS, resource_profile
from backend.modules.modeling.publications import read_publications
from backend.modules.modeling.serving_contracts import ModelServingProfileCreate
from backend.modules.modeling.serving_cost import request_cost_ceiling

#: ``ck_inference_policy_concurrency`` upper bound.
MAX_POLICY_CONCURRENT_REQUESTS = 10_000


def standard_request_concurrency(
    profiles: list[ModelServingProfile], *, monthly_budget_microusd: int
) -> int:
    """Live requests the standard deployments can serve at once, within the budget.

    Each standard profile backs its own deployment, which serves up to
    ``concurrent_requests`` per replica across ``max_replicas`` replicas; the
    organization policy counts every request in the organization, so its limit
    is their sum. GPU training concurrency says nothing about serving capacity.
    Admission checks the monthly budget against settled cost plus one request's
    worst case, so the limit never exceeds the number of worst-case requests the
    whole monthly budget covers: concurrency cannot carry spend past the cap.
    """

    unique = {row.id: row for row in profiles}.values()
    capacity = sum(row.concurrent_requests * row.max_replicas for row in unique)
    worst_case = max((request_cost_ceiling(row) for row in unique), default=0)
    affordable = monthly_budget_microusd // worst_case if worst_case else capacity
    return max(1, min(capacity, affordable, MAX_POLICY_CONCURRENT_REQUESTS))


def enable_standard_profiles(
    session: Session, *, tenant_id: uuid.UUID | None, actor_id: uuid.UUID
) -> tuple[ModelInferencePolicy, list[ModelServingProfile]]:
    if tenant_id is None:
        raise HTTPException(422, "Select an organization")
    tenant = session.exec(
        select(Tenant).where(Tenant.id == tenant_id).with_for_update()
    ).one_or_none()
    if tenant is None:
        raise HTTPException(404, "Organization not found")
    compute = session.exec(
        select(ModelComputePolicy).where(
            ModelComputePolicy.tenant_id == tenant_id,
            col(ModelComputePolicy.project_id).is_(None),
            ModelComputePolicy.enabled,
        )
    ).one_or_none()
    if compute is None or compute.max_concurrent_gpu_runs < 1:
        raise HTTPException(409, "Set a model compute budget and allow GPU work first")
    publications = [
        row
        for row in read_publications(session)
        if row.role in {"entity_extractor", "resolution_scorer"}
        and row.state == "available"
        and row.withdrawn_at is None
        and row.certification.get("eligible") is True
        and publication_available(session, row.id)
    ]
    if not publications:
        raise HTTPException(409, "No standard models are currently published")
    policy = session.exec(
        select(ModelInferencePolicy)
        .where(
            ModelInferencePolicy.tenant_id == tenant_id,
            col(ModelInferencePolicy.project_id).is_(None),
        )
        .with_for_update()
    ).one_or_none()
    if policy is not None and not policy.enabled:
        raise HTTPException(409, "The organization inference policy is disabled")
    existing = list(
        session.exec(
            select(ModelServingProfile).where(ModelServingProfile.tenant_id == tenant_id)
        ).all()
    )
    profiles = []
    for publication in publications:
        shape = publication.provider_identity.get("resource_profile")
        if not isinstance(shape, dict) or set(shape) != set(PROFILE_FIELDS):
            raise HTTPException(409, "The published model has an invalid serving profile")
        profile = next(
            (row for row in existing if row.enabled and resource_profile(row) == shape), None
        )
        if profile is None:
            name = "standard-" + canonical_hash(shape)[:24]
            if any(row.name == name for row in existing):
                raise HTTPException(409, "A standard model profile is disabled or changed")
            values = {key: value for key, value in shape.items() if key != "provider"}
            validated = ModelServingProfileCreate.model_validate(
                {
                    **values,
                    "name": name,
                    "display_name": publication.name,
                    "rate_source": "published",
                }
            )
            profile = ModelServingProfile(
                **validated.model_dump(),
                provider=shape["provider"],
                tenant_id=tenant_id,
                created_by=actor_id,
            )
            session.add(profile)
            session.flush()
            existing.append(profile)
        profiles.append(profile)
    if policy is None:
        policy = ModelInferencePolicy(
            tenant_id=tenant_id,
            monthly_budget_microusd=compute.monthly_budget_microusd,
            per_request_limit_microusd=compute.per_run_limit_microusd,
            max_concurrent_requests=standard_request_concurrency(
                profiles, monthly_budget_microusd=compute.monthly_budget_microusd
            ),
            allowed_profile_ids=[],
            allowed_regions=[],
            updated_by=actor_id,
        )
    if any(
        request_cost_ceiling(profile)
        > min(policy.monthly_budget_microusd, policy.per_request_limit_microusd)
        for profile in profiles
    ):
        raise HTTPException(409, "The inference budget is too low for a standard model profile")
    policy.allowed_profile_ids = sorted(
        set(policy.allowed_profile_ids) | {str(row.id) for row in profiles}
    )
    policy.allowed_regions = sorted(set(policy.allowed_regions) | {row.region for row in profiles})
    policy.updated_by = actor_id
    session.add(policy)
    session.flush()
    return policy, profiles
