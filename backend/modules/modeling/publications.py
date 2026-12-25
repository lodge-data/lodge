"""Explicit publication of pinned public weights, independent of consumer data and budgets."""

from __future__ import annotations

import hashlib
import json
import uuid

from fastapi import HTTPException
from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.core.auth.system_admin import is_system_admin_request, is_system_admin_user
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.modeling.publications import PlatformModelPublication
from backend.models.modeling.serving import ModelDeployment
from backend.modules.modeling.managed_specs import canonical_hash, spec_for_version
from backend.modules.modeling.publication_access import publication_command, require_publications
from backend.modules.modeling.publication_certification import (
    EvidenceReference,
    verify_publication_evidence,
)
from backend.modules.modeling.publication_files import QualificationFiles
from backend.modules.modeling.publication_provider import observe_publication_provider
from backend.modules.object_storage import (
    ObjectNotFoundError,
    get_object_storage,
    project_storage_scope,
)


def qualify_platform_model(
    session_factory,
    *,
    deployment_id: uuid.UUID,
    certification: EvidenceReference,
    actor: AuthUser,
    checkpoint,
    source_guard,
) -> dict:
    """Worker-only complete verification; returns protected evidence without publishing."""
    if not is_system_admin_user(actor):
        raise HTTPException(403, "System administrator publication authority required")
    checkpoint("Checking original provider identity", 0, None)
    with session_factory() as session:
        require_publications(session)
        deployment = session.get(ModelDeployment, deployment_id)
        if deployment is None or deployment.status != "ready":
            raise HTTPException(409, "A ready original provider deployment is required")
        model, version, identity = observe_publication_provider(session, deployment, actor)
        spec = spec_for_version(version)
        tenant, project = deployment.tenant_id, deployment.project_id
        manifest_key, manifest_sha = (
            deployment.serving_manifest_key,
            deployment.serving_manifest_sha256,
        )
        version_id = version.id
        specification = json.loads(
            version.training_summary["managed_registration"]["specification"]
        )
    with project_storage_scope(tenant, project):
        manifest_bytes = get_object_storage().get(manifest_key)
    if hashlib.sha256(manifest_bytes).hexdigest() != manifest_sha:
        raise HTTPException(409, "Original serving manifest failed content verification")
    manifest = json.loads(manifest_bytes)
    if (
        str(manifest.get("model_version_id")) != str(version_id)
        or manifest.get("artifact", {}).get("sha256") != spec.artifact_sha256
    ):
        raise HTTPException(409, "Original serving manifest identity changed")
    files = QualificationFiles(
        session_factory,
        project_id=project,
        tenant_id=tenant,
        actor=actor,
        checkpoint=checkpoint,
        source_guard=source_guard,
    )
    verified = verify_publication_evidence(
        files,
        certification,
        spec=spec,
        image=identity["image"],
        provider_deployment_id=str(deployment_id),
        provider_version_id=str(version_id),
        provider_revision=identity["provider_revision"],
        provider_resource_id=identity["resource_id"],
        provider_footprint_sha256=identity["provider_footprint_sha256"],
        checkpoint=checkpoint,
    )
    checkpoint("Rechecking qualified provider identity", 0, None)
    with session_factory() as session:
        current = session.get(ModelDeployment, deployment_id)
        if current is None or observe_publication_provider(session, current, actor)[2] != identity:
            raise HTTPException(409, "Provider changed during qualification")
    return {
        "schema": "lodge.platform-model-qualification.v1",
        "deployment_id": str(deployment_id),
        "model_version_id": str(version_id),
        "publication_data": {
            "specification": specification,
            "provider_identity": identity,
            "certification": {
                "eligible": verified["eligible"],
                "unavailable_reason": verified["unavailable_reason"],
                "evidence_bundle_sha256": certification.sha256,
                "model_identity": verified["evidence"]["identity"],
                "precision_shortfall_accepted": verified["precision_shortfall_accepted"],
                **({"m1_quality_accepted": True} if verified["m1_quality_accepted"] else {}),
                **(
                    {"calibration": verified["calculated_gates"]["quality"]["calibration"]}
                    if "calibration" in verified["calculated_gates"].get("quality", {})
                    else {}
                ),
            },
        },
        "calculated_gates": verified,
        "source_files": [
            {"file_id": str(file_id), "sha256": digest} for file_id, digest in files.sources.items()
        ],
    }


def publish_qualified_model(
    session: Session, *, qualification_job_id: uuid.UUID, actor: AuthUser
) -> PlatformModelPublication:
    """Publish only a sealed job under its original, still-authorized publisher."""
    from backend.modules.modeling.qualification_jobs import publication_data

    require_publications(session)
    if not is_system_admin_request(actor):
        raise HTTPException(403, "System administrator publication authority required")
    from backend.core.db.session import get_control_session
    from backend.models.modeling.qualification import ModelQualificationRun

    job = session.get(ModelQualificationRun, qualification_job_id)
    if job is None or job.requested_by != uuid.UUID(actor.user_id):
        raise HTTPException(403, "The original qualification publisher is required")
    provider = session.get(ModelDeployment, job.deployment_id)
    if provider is None:
        raise HTTPException(409, "Qualified provider no longer exists")
    # Source capability reads bind a tenantless admin to their source project.
    # Keep that scope and its fresh governed connection separate from the global write.
    with tenant_scope(provider.tenant_id), get_control_session() as reader:
        original = reader.get(ModelDeployment, job.deployment_id)
        if original is None:
            raise HTTPException(409, "Qualified provider no longer exists")
        observed = observe_publication_provider(reader, original, actor)[2]
    data = publication_data(session, qualification_job_id, actor)
    if observed != data["provider_identity"]:
        raise HTTPException(409, "Qualified provider changed; complete a fresh qualification")
    result = publication_command(
        session,
        "publish",
        {
            "id": str(uuid.uuid4()),
            "qualification_job_id": str(qualification_job_id),
            "provider_identity": observed,
        },
    )
    publication = session.get(PlatformModelPublication, uuid.UUID(result["id"]))
    if publication is None:
        raise HTTPException(409, "Publication was not persisted")
    return publication


def publish_standard_model(
    session: Session, *, deployment_id: uuid.UUID, actor: AuthUser
) -> PlatformModelPublication:
    """Publish an operator-approved M1/M3 release without a qualification job."""
    from backend.core.db.session import get_control_session
    from backend.core.policies.compliance_gates import (
        ProjectPolicyOperation,
        verify_project_export_controls,
        verify_project_irb_active,
    )
    from backend.modules.modeling.publication_calibration import calibration_projection

    require_publications(session)
    if not is_system_admin_request(actor):
        raise HTTPException(403, "System administrator publication authority required")
    provider = session.get(ModelDeployment, deployment_id)
    if provider is None or provider.tenant_id is None:
        raise HTTPException(409, "Original model provider is unavailable")
    with tenant_scope(provider.tenant_id), get_control_session() as reader:
        original = reader.get(ModelDeployment, deployment_id)
        if original is None:
            raise HTTPException(409, "Original model provider is unavailable")
        _model, version, identity = observe_publication_provider(reader, original, actor)
        spec = spec_for_version(version)
        if spec.role not in {"entity_extractor", "resolution_scorer"}:
            raise HTTPException(422, "Only M1 and M3 are standard offerings")
        verify_project_irb_active(
            reader, original.project_id, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        verify_project_export_controls(
            reader, original.project_id, actor, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        specification = json.loads(
            version.training_summary["managed_registration"]["specification"]
        )
        model_identity = {
            "manifest_sha256": canonical_hash(spec.manifest),
            "environment_lock_sha256": canonical_hash(spec.environment_lock),
        }
        if (
            model_identity["manifest_sha256"] != version.manifest_sha256
            or model_identity["environment_lock_sha256"] != version.environment_lock_sha256
        ):
            raise HTTPException(409, "Model artifact identity changed")
        data = {
            "id": str(uuid.uuid4()),
            "provider_identity": identity,
            "specification": specification,
            "model_identity": model_identity,
        }
        if spec.role == "resolution_scorer":
            entries = [row for row in spec.manifest["files"] if row["path"] == "reranker_meta.json"]
            if len(entries) != 1 or entries[0]["sha256"] != spec.runtime_identity_sha256:
                raise HTTPException(409, "Model calibration metadata is unavailable")
            prefix = spec.artifact_key.rpartition("/")[0]
            if not prefix:
                raise HTTPException(409, "Model artifact source is unavailable")
            try:
                with project_storage_scope(original.tenant_id, original.project_id):
                    metadata = get_object_storage().get(prefix + "/reranker_meta.json")
            except ObjectNotFoundError as exc:
                raise HTTPException(409, "Model calibration metadata is unavailable") from exc
            if len(metadata) != entries[0]["size_bytes"]:
                raise HTTPException(409, "Model calibration metadata changed")
            try:
                data["calibration"] = calibration_projection(metadata, spec)
            except (KeyError, TypeError, ValueError) as exc:
                raise HTTPException(409, "Model calibration metadata is invalid") from exc
        if observe_publication_provider(reader, original, actor)[2] != identity:
            raise HTTPException(409, "Model provider changed during publication")
    result = publication_command(session, "publish_standard", data)
    publication = session.get(PlatformModelPublication, uuid.UUID(result["id"]))
    if publication is None:
        raise HTTPException(409, "Publication was not persisted")
    return publication


def read_publications(session: Session) -> list[PlatformModelPublication]:
    require_publications(session)
    return list(
        session.exec(select(PlatformModelPublication).order_by(PlatformModelPublication.name)).all()
    )
