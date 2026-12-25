"""Create explicit consumer-owned model pins without provisioning duplicate compute."""

from __future__ import annotations

import json
import uuid

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.policies.project_policy import ProjectPolicyOperation, enforce_project_policy
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelAsset, ModelRelease, ModelVersion
from backend.models.modeling.publications import PlatformModelBinding, PlatformModelPublication
from backend.models.modeling.serving import ModelDeployment
from backend.modules.modeling.card_contracts import ModelCardWrite
from backend.modules.modeling.cards import create_model_card_revision
from backend.modules.modeling.deployments import ModelDeploymentError, _profile_and_policy
from backend.modules.modeling.managed_specs import (
    ManagedModelImport,
    canonical_hash,
    registration_evidence,
)
from backend.modules.modeling.publication_access import (
    require_publication_role,
    require_publications,
)
from backend.modules.modeling.publication_profiles import resource_profile
from backend.modules.modeling.serving_cost import request_cost_ceiling
from backend.modules.modeling.serving_intents import inference_actor, register_intent
from backend.modules.modeling.snapshot_access import capture_version


def bind_platform_model(
    session: Session,
    *,
    project_id: uuid.UUID,
    publication_id: uuid.UUID,
    serving_profile_id: uuid.UUID,
    user: AuthUser,
    name: str | None = None,
    make_default_encoder: bool = False,
) -> ModelDeployment:
    """A write authorized in the consumer project; reads never call this function."""
    require_publications(session)
    actor = inference_actor(uuid.UUID(user.user_id))
    project = verify_project_access(session, project_id, user, capability="model.write")
    verify_project_access(session, project_id, user, capability="model.release")
    if project.tenant_id != get_tenant_id():
        raise HTTPException(403, "Select the consumer organization")
    enforce_project_policy(
        session,
        project_id=project_id,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        actor=user,
    )
    publication = session.get(PlatformModelPublication, publication_id)
    if (
        publication is None
        or publication.state != "available"
        or publication.withdrawn_at is not None
        or publication.certification.get("eligible") is not True
    ):
        raise HTTPException(409, "This published model is not available for inference")
    require_publication_role(publication.role)
    spec = ManagedModelImport.model_validate(publication.specification)
    branch = current_project_branch_id()
    if make_default_encoder:
        if spec.role != "entity_encoder":
            raise HTTPException(422, "Only an entity encoder can be the default encoder")
        from backend.models.projects.projects import Project

        # Serialize competing first-bind actions; an existing default is never replaced.
        session.exec(select(Project).where(Project.id == project_id).with_for_update()).one()
        existing = session.exec(
            select(ModelAsset.id).where(
                ModelAsset.project_id == project_id,
                col(ModelAsset.tenant_id).is_not_distinct_from(project.tenant_id),
                branch_scope_clause(ModelAsset),
                col(ModelAsset.archived_at).is_(None),
                col(ModelAsset.release_policy)["entity_encoder"]["enabled"].as_boolean().is_(True),
                col(ModelAsset.release_policy)["entity_encoder"]["default"].as_boolean().is_(True),
            )
        ).first()
        if existing is not None:
            raise HTTPException(409, "This project branch already has a default entity encoder")
    scope = {"tenant_id": project.tenant_id, "project_id": project_id, "project_branch_id": branch}
    policy = {
        "enabled": True,
        "default": make_default_encoder,
        "channel": "published",
        "served_model_id": spec.served_model_id,
    }
    if spec.render_version is not None:
        policy["render_version"] = spec.render_version
    model = ModelAsset(
        **scope,
        name=name if name is not None else spec.name,
        description=spec.description,
        task_type="classification",
        target_column={
            "entity_extractor": "extraction",
            "entity_encoder": "embedding",
            "resolution_scorer": "resolution_outcome",
        }[spec.role],
        input_schema=spec.input_schema,
        output_schema=spec.output_schema,
        training_spec={
            "kind": "lodge_managed_import",
            "served_model_id": spec.served_model_id,
            "manifest": spec.manifest,
            "environment_lock": spec.environment_lock,
            "runtime_identity_sha256": spec.runtime_identity_sha256,
        },
        release_policy={spec.role: policy},
        created_by=actor,
        updated_by=actor,
    )
    try:
        profile, inference_policy = _profile_and_policy(
            session, model=model, profile_id=serving_profile_id
        )
    except ModelDeploymentError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}
        ) from exc
    expected_runtime = {
        "entity_extractor": "lodge_m1_extractor",
        "entity_encoder": "lodge_m2_encoder",
        "resolution_scorer": "lodge_m3_resolver",
    }[spec.role]
    if profile.runtime_kind != expected_runtime:
        raise HTTPException(409, "Consumer policy does not permit this model runtime")
    if resource_profile(profile) != publication.provider_identity.get("resource_profile"):
        raise HTTPException(409, "Consumer profile differs from the model resource profile")
    if request_cost_ceiling(profile) > min(
        inference_policy.per_request_limit_microusd, inference_policy.monthly_budget_microusd
    ):
        raise HTTPException(409, "The model resource profile exceeds consumer spending caps")
    session.add(model)
    session.flush()
    version = ModelVersion(
        **scope,
        model_id=model.id,
        version=1,
        state="approved",
        source_kind="managed_import",
        runtime_kind="approved_custom",
        artifact_key=spec.artifact_key,
        artifact_sha256=spec.artifact_sha256,
        artifact_size_bytes=spec.artifact_size_bytes,
        manifest_key=spec.manifest_key,
        manifest_sha256=canonical_hash(spec.manifest),
        environment_lock_key=spec.environment_lock_key,
        environment_lock_sha256=canonical_hash(spec.environment_lock),
        input_schema=spec.input_schema,
        output_schema=spec.output_schema,
        metrics_summary=spec.metrics_summary,
        training_summary={
            "managed_registration": registration_evidence(
                json.dumps(
                    publication.specification, sort_keys=True, separators=(",", ":")
                ).encode(),
                source="platform-publication:" + str(publication.id),
                model_version=1,
                channel="published",
            )
        },
        created_by=actor,
        approved_by=actor,
        approved_at=utcnow(),
    )
    session.add(version)
    session.flush()
    capture_version(session, version, sources=[{"asset_kind": "model", "asset_id": str(model.id)}])
    release = ModelRelease(
        **scope,
        model_id=model.id,
        model_version_id=version.id,
        channel="published",
        released_by=actor,
        released_at=utcnow(),
    )
    session.add(release)
    session.flush()
    create_model_card_revision(
        session,
        model=model,
        actor_id=actor,
        body=ModelCardWrite(
            model_version_id=version.id, review_status="approved", **spec.card.model_dump()
        ),
    )
    provider = publication.provider_identity
    deployment = ModelDeployment(
        **scope,
        model_id=model.id,
        model_version_id=version.id,
        model_release_id=release.id,
        serving_profile_id=profile.id,
        inference_policy_id=inference_policy.id,
        channel="published",
        status="ready",
        phase="ready_shared",
        provider="azure_container_apps",
        provider_resource_id=None,
        provider_app_name=provider["app_name"],
        provider_fqdn=provider["fqdn"],
        region=provider["region"],
        min_replicas=0,
        max_replicas=1,
        serving_manifest_key=provider["serving_manifest_key"],
        serving_manifest_sha256=provider["serving_manifest_sha256"],
        cost_reconciliation_status="shared_usage",
        provisioned_at=utcnow(),
        requested_by=actor,
        progress={"message": "Standard model runtime", "publication_id": str(publication.id)},
    )
    session.add(deployment)
    session.flush()
    session.add(
        PlatformModelBinding(
            **scope,
            deployment_id=deployment.id,
            publication_id=publication.id,
            publication_digest=publication.digest,
        )
    )
    session.flush()
    register_intent(session, deployment)
    return deployment
