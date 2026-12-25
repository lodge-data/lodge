"""Register a newly reviewed managed version without recertifying saved content."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.auth.asset_capability import assets_write_denied
from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.ops.audit_log import record_event
from backend.core.policies.project_policy import ProjectPolicyOperation, enforce_project_policy
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.modeling.cards import ModelCardRevision
from backend.models.modeling.lifecycle import ModelAsset, ModelRelease, ModelVersion
from backend.modules.assets import AssetKind
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.modeling.card_contracts import ModelCardWrite
from backend.modules.modeling.cards import create_model_card_revision
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.managed_specs import (
    MAX_SPEC_BYTES,
    ManagedModelImport,
    registration_evidence,
    verified_spec,
)
from backend.modules.modeling.managed_specs import (
    canonical_hash as _canonical_hash,
)
from backend.modules.modeling.releases import release_model_version
from backend.modules.modeling.snapshot_access import capture_version, require_version
from backend.modules.object_storage import ObjectStorageError, get_object_storage


def _auth_user(actor: User) -> AuthUser:
    return AuthUser(
        user_id=str(actor.id),
        email=actor.email,
        display_name=actor.display_name,
        is_admin=actor.is_admin,
        tenant_id=actor.tenant_id,
    )


def authorize_registration(session: Session, project_id: uuid.UUID, actor_id: uuid.UUID) -> User:
    """Require the live person, project capabilities and ordinary write policies."""
    principal = get_access_principal()
    if principal is None or principal.kind != "user" or principal.principal_id != str(actor_id):
        raise ModelAdmissionError(
            "managed_actor_required", "A current person is required", status_code=403
        )
    actor = session.exec(
        select(User).where(User.id == actor_id).execution_options(populate_existing=True)
    ).one_or_none()
    if actor is None or not actor.is_active or (actor.tenant_id is None and not actor.is_admin):
        raise ModelAdmissionError(
            "managed_actor_unavailable", "The person is unavailable", status_code=403
        )
    project = verify_project_access(session, project_id, actor, capability="model.write")
    verify_project_access(session, project_id, actor, capability="model.release")
    if get_tenant_id() != project.tenant_id or current_project_branch_id() is not None:
        raise ModelAdmissionError(
            "managed_scope_invalid",
            "Select the project's Main branch and organization",
            status_code=403,
        )
    enforce_project_policy(
        session,
        project_id=project_id,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        actor=_auth_user(actor),
    )
    return actor


@dataclass(frozen=True)
class ManagedVersionRegistration:
    model_id: uuid.UUID
    version: int
    channel: str
    specification_sha256: str
    version_id: uuid.UUID | None = None
    release_id: uuid.UUID | None = None
    created: bool = False


def _verify_stored_evidence(spec: ManagedModelImport) -> None:
    storage = get_object_storage()
    for key, expected in (
        (spec.manifest_key, spec.manifest),
        (spec.environment_lock_key, spec.environment_lock),
    ):
        try:
            if storage.stored_size(key) > MAX_SPEC_BYTES:
                raise ValueError("Managed evidence object exceeds 1 MiB")
            payload = storage.get(key)
        except ObjectStorageError as exc:
            raise ModelAdmissionError(
                "managed_evidence_unavailable",
                "Managed evidence could not be read",
                status_code=503,
            ) from exc
        try:
            value = json.loads(payload)
        except (ValueError, UnicodeError):
            raise ValueError("Stored managed evidence is not JSON") from None
        if value != expected or hashlib.sha256(payload).hexdigest() != _canonical_hash(expected):
            raise ValueError(
                "Stored managed evidence differs from the independently pinned specification"
            )


def register_managed_version(
    session: Session,
    *,
    project_id: uuid.UUID,
    model_id: uuid.UUID,
    actor_id: uuid.UUID,
    specification: bytes,
    specification_sha256: str,
    specification_source: str,
    expected_version: int,
    channel: str,
    dry_run: bool = False,
) -> ManagedVersionRegistration:
    """Create only a version, original receipt, reviewed card and staging release.

    The supplied byte pin must come from independently reviewed immutable source.
    It is an operator assertion, never reconstructed from an old database version.
    The complete source bytes are retained in the new receipt-bound version.
    """
    spec = verified_spec(specification, specification_sha256)
    if not specification_source.strip() or len(specification_source) > 2048:
        raise ValueError(
            "Specify the independently reviewed immutable source (at most 2048 characters)"
        )
    if expected_version < 1 or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", channel):
        raise ValueError("Specify a positive model version and a valid staging channel")
    actor = authorize_registration(session, project_id, actor_id)
    model = session.exec(
        select(ModelAsset)
        .where(
            ModelAsset.id == model_id,
            ModelAsset.project_id == project_id,
            ModelAsset.tenant_id == get_tenant_id(),
            main_owned_clause(ModelAsset),
            col(ModelAsset.archived_at).is_(None),
        )
        .with_for_update()
    ).one_or_none()
    if model is None:
        raise ModelAdmissionError("managed_model_not_found", "Model not found", status_code=404)
    if assets_write_denied(session, project_id, AssetKind.MODEL, [model.id]):
        raise ModelAdmissionError("managed_model_not_found", "Model not found", status_code=404)
    role = (model.release_policy or {}).get(spec.role)
    if (
        model.training_spec.get("kind") != "lodge_managed_import"
        or model.task_type != "classification"
        or model.input_schema != spec.input_schema
        or model.output_schema != spec.output_schema
        or not isinstance(role, dict)
        or role.get("enabled") is not True
        or role.get("served_model_id") != spec.served_model_id
    ):
        raise ValueError(
            "The pinned specification is incompatible with this managed model's role or schemas"
        )
    serving_channels = {"production"} | {
        value.get("channel", "production")
        for value in model.release_policy.values()
        if isinstance(value, dict) and isinstance(value.get("channel", "production"), str)
    }
    if channel in serving_channels:
        raise ValueError("Choose a staging channel that is not serving this model")
    _verify_stored_evidence(spec)
    provenance = registration_evidence(
        specification,
        source=specification_source,
        model_version=expected_version,
        channel=channel,
    )
    version_scope = (
        ModelVersion.model_id == model.id,
        main_owned_clause(ModelVersion),
    )
    existing = session.exec(
        select(ModelVersion).where(*version_scope, ModelVersion.version == expected_version)
    ).one_or_none()
    active = session.exec(
        select(ModelRelease).where(
            ModelRelease.model_id == model.id,
            main_owned_clause(ModelRelease),
            ModelRelease.channel == channel,
            col(ModelRelease.superseded_at).is_(None),
        )
    ).one_or_none()
    if existing is not None:
        if (
            existing.training_summary != {"managed_registration": provenance}
            or existing.state != "approved"
            or active is None
            or active.model_version_id != existing.id
        ):
            raise ValueError(
                "Expected model version already exists with different "
                "registration evidence or release"
            )
        require_version(session, existing)
        card_id = session.exec(
            select(ModelCardRevision.id).where(
                ModelCardRevision.model_version_id == existing.id,
                ModelCardRevision.review_status == "approved",
            )
        ).first()
        if card_id is None:
            raise ValueError("Existing registration has no approved card")
        return ManagedVersionRegistration(
            model.id, expected_version, channel, specification_sha256, existing.id, active.id
        )
    next_version = (
        session.exec(select(func.max(ModelVersion.version)).where(*version_scope)).one() or 0
    ) + 1
    if expected_version != next_version:
        raise ValueError(f"Expected next model version is {next_version}")
    if active is not None:
        raise ValueError("The staging channel already has an active release")
    if dry_run:
        return ManagedVersionRegistration(model.id, expected_version, channel, specification_sha256)
    now = utcnow()
    version = ModelVersion(
        tenant_id=model.tenant_id,
        project_id=project_id,
        project_branch_id=None,
        model_id=model.id,
        version=expected_version,
        state="approved",
        runtime_kind="approved_custom",
        source_kind="managed_import",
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
        training_summary={"managed_registration": provenance},
        created_by=actor.id,
        approved_by=actor.id,
        approved_at=now,
    )
    session.add(version)
    session.flush()
    capture_version(session, version, sources=[{"asset_kind": "model", "asset_id": str(model.id)}])
    release = release_model_version(
        session, model=model, version_id=version.id, channel=channel, actor_id=actor.id
    )
    card = create_model_card_revision(
        session,
        model=model,
        actor_id=actor.id,
        body=ModelCardWrite(
            model_version_id=version.id, review_status="approved", **spec.card.model_dump()
        ),
    )
    evidence = {
        "model_version_id": str(version.id),
        "model_release_id": str(release.id),
        "card_revision_id": str(card.id),
        "specification_sha256": specification_sha256,
        "specification_source": specification_source,
        "channel": channel,
        "artifact_sha256": spec.artifact_sha256,
    }
    record_event(
        session=session,
        event_type="model.managed_version.registered",
        required=True,
        actor=_auth_user(actor),
        target_type="model",
        target_id=str(model.id),
        details={"project_id": str(project_id), **evidence},
    )
    publish_and_persist(
        session,
        build_domain_event(
            "model.version.approved",
            actor_id=actor.id,
            asset_kind="model",
            asset_id=model.id,
            project_id=project_id,
            tenant_id=model.tenant_id,
            payload=evidence,
        ),
    )
    return ManagedVersionRegistration(
        model.id, expected_version, channel, specification_sha256, version.id, release.id, True
    )
