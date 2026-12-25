"""Read-only tenant discovery; availability never creates a budget, profile or binding."""

from __future__ import annotations

import uuid
from typing import Literal, cast

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferencePolicy,
    ModelServingProfile,
)
from backend.modules.modeling.deployments import ACTIVE_DEPLOYMENT_STATUSES
from backend.modules.modeling.publication_access import (
    publication_available,
    publication_role_entitled,
)
from backend.modules.modeling.publication_contracts import PlatformModelPublicationRead
from backend.modules.modeling.publication_profiles import resource_profile
from backend.modules.modeling.publications import read_publications
from backend.modules.modeling.serving_cost import request_cost_ceiling


def publication_catalog(session: Session, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None):
    policies = session.exec(
        select(ModelInferencePolicy).where(
            ModelInferencePolicy.tenant_id == tenant_id,
            ModelInferencePolicy.enabled,
            (col(ModelInferencePolicy.project_id) == project_id)
            | col(ModelInferencePolicy.project_id).is_(None),
        )
    ).all()
    project_policies = [p for p in policies if p.project_id == project_id]
    policy = next(iter(project_policies or policies), None)
    capacity = True
    if policy is not None:
        active = (
            select(func.count())
            .select_from(ModelDeployment)
            .where(
                ModelDeployment.tenant_id == tenant_id,
                col(ModelDeployment.status).in_(ACTIVE_DEPLOYMENT_STATUSES),
            )
        )
        if policy.project_id is not None:
            active = active.where(ModelDeployment.project_id == project_id)
        capacity = session.exec(active).one() < policy.max_active_deployments
    profiles = session.exec(
        select(ModelServingProfile).where(
            ModelServingProfile.tenant_id == tenant_id, ModelServingProfile.enabled
        )
    ).all()
    result = []
    for publication in read_publications(session):
        if not publication_role_entitled(publication.role):
            continue
        runtime = {
            "entity_extractor": "lodge_m1_extractor",
            "entity_encoder": "lodge_m2_encoder",
            "resolution_scorer": "lodge_m3_resolver",
        }[publication.role]
        permitted = [
            p.id
            for p in profiles
            if policy is not None
            and capacity
            and p.runtime_kind == runtime
            and str(p.id) in policy.allowed_profile_ids
            and p.region in policy.allowed_regions
            and resource_profile(p) == publication.provider_identity.get("resource_profile")
            and request_cost_ceiling(p) <= policy.per_request_limit_microusd
            and request_cost_ceiling(p) <= policy.monthly_budget_microusd
        ]
        reason = publication.unavailable_reason
        if publication.withdrawn_at is not None:
            reason = "This publication was withdrawn"
        elif publication.state == "available":
            if not publication_available(session, publication.id):
                reason = "The model provider or active release is unavailable"
            elif policy is None:
                reason = "No enabled inference policy covers this project"
            elif not capacity:
                reason = "The consumer active deployment limit is reached"
            elif not permitted:
                reason = "Consumer policy has no permitted model resource profile within its caps"
        result.append(
            PlatformModelPublicationRead(
                id=publication.id,
                name=publication.name,
                role=cast(
                    Literal["entity_extractor", "entity_encoder", "resolution_scorer"],
                    publication.role,
                ),
                artifact_sha256=publication.specification["artifact_sha256"],
                runtime_kind=runtime,
                certification_eligible=(
                    publication.certification["eligible"] is True
                    and publication.certification.get("operator_approved") is not True
                ),
                available=publication.state == "available" and reason is None,
                unavailable_reason=reason,
                permitted_serving_profile_ids=permitted,
            )
        )
    return result
