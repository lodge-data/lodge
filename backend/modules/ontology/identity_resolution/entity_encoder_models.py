"""Governed Lodge M2 deployments eligible for entity-embedding blocking."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, scoped_row_visible
from backend.migrations.release import revision_is_applied
from backend.models.modeling.cards import ModelCardRevision
from backend.models.modeling.lifecycle import ModelAsset, ModelRelease, ModelVersion
from backend.models.modeling.serving import ModelDeployment, ModelServingProfile
from backend.modules.modeling.publication_access import publication_ready
from backend.modules.modeling.snapshot_access import require_version


def require_entity_encoder_custody(session: Session) -> None:
    """Preparation remains compatible; managed vectors wait for actual runtime activation."""
    readable = session.scalar(
        text(
            "SELECT has_table_privilege(current_user,"
            "to_regclass('public.alembic_version'),'SELECT')"
        )
    )
    if not readable or not revision_is_applied(session, "0754b"):
        raise HTTPException(409, "Managed entity embeddings are awaiting runtime activation")


@dataclass(frozen=True)
class ReadyEntityEncoder:
    model_id: uuid.UUID
    model_version_id: uuid.UUID
    deployment_id: uuid.UUID
    served_model_id: str
    artifact_sha256: str

    @property
    def embedding_version(self) -> str:
        return f"model-asset-{self.model_version_id}-{self.artifact_sha256[:12]}"


def _entity_encoder_policy(model: ModelAsset) -> dict:
    value = (model.release_policy or {}).get("entity_encoder")
    return value if isinstance(value, dict) else {}


def _is_azure_app_hostname(value: str | None) -> bool:
    hostname = str(value or "").strip().lower().rstrip(".")
    return hostname.endswith(".azurecontainerapps.io") and "/" not in hostname


def _ready_encoder_for_model(
    session: Session,
    *,
    model: ModelAsset,
) -> ReadyEntityEncoder | None:
    policy = _entity_encoder_policy(model)
    if policy.get("enabled") is not True or policy.get("default") is not True:
        return None
    served_model_id = str(policy.get("served_model_id") or "").strip()
    channel = str(policy.get("channel") or "production").strip()
    if not served_model_id or not channel:
        return None
    release = session.exec(
        select(ModelRelease).where(
            ModelRelease.model_id == model.id,
            ModelRelease.channel == channel,
            col(ModelRelease.superseded_at).is_(None),
            branch_scope_clause(ModelRelease),
        )
    ).one_or_none()
    return _ready_encoder_for_release(session, model=model, release=release)


def _ready_encoder_for_release(
    session: Session,
    *,
    model: ModelAsset,
    release: ModelRelease | None,
    deployment: ModelDeployment | None = None,
) -> ReadyEntityEncoder | None:
    policy = _entity_encoder_policy(model)
    served_model_id = str(policy.get("served_model_id") or "").strip()
    if (
        model.archived_at is not None
        or not scoped_row_visible(model)
        or policy.get("enabled") is not True
        or not served_model_id
        or release is None
        or release.superseded_at is not None
        or release.model_id != model.id
        or release.project_id != model.project_id
        or release.tenant_id != model.tenant_id
        or not scoped_row_visible(release)
    ):
        return None
    require_entity_encoder_custody(session)
    version = session.get(ModelVersion, release.model_version_id)
    if (
        version is None
        or version.model_id != model.id
        or version.project_id != model.project_id
        or version.tenant_id != model.tenant_id
        or version.state != "approved"
        or not scoped_row_visible(version)
    ):
        return None
    if deployment is None:
        deployment = session.exec(
            select(ModelDeployment)
            .where(
                ModelDeployment.model_release_id == release.id,
                ModelDeployment.status == "ready",
                branch_scope_clause(ModelDeployment),
            )
            .order_by(col(ModelDeployment.provisioned_at).desc())
        ).first()
    if (
        deployment is None
        or deployment.status != "ready"
        or deployment.model_release_id != release.id
        or deployment.channel != release.channel
        or deployment.model_id != model.id
        or deployment.model_version_id != version.id
        or deployment.project_id != model.project_id
        or deployment.tenant_id != model.tenant_id
        or not _is_azure_app_hostname(deployment.provider_fqdn)
        or not scoped_row_visible(deployment)
        or not publication_ready(session, deployment.id)
    ):
        return None
    profile = session.get(ModelServingProfile, deployment.serving_profile_id)
    if (
        profile is None
        or not profile.enabled
        or profile.tenant_id != model.tenant_id
        or profile.runtime_kind != "lodge_m2_encoder"
    ):
        return None
    card = session.exec(
        select(ModelCardRevision).where(
            ModelCardRevision.model_version_id == version.id,
            ModelCardRevision.review_status == "approved",
            branch_scope_clause(ModelCardRevision),
        )
    ).first()
    if (
        card is None
        or card.model_id != model.id
        or card.project_id != model.project_id
        or card.tenant_id != model.tenant_id
        or not scoped_row_visible(card)
    ):
        return None
    require_version(session, version)
    return ReadyEntityEncoder(
        model_id=model.id,
        model_version_id=version.id,
        deployment_id=deployment.id,
        served_model_id=served_model_id,
        artifact_sha256=version.artifact_sha256,
    )


def default_ready_entity_encoder(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> ReadyEntityEncoder | None:
    models = session.exec(
        select(ModelAsset)
        .where(
            ModelAsset.project_id == project_id,
            branch_scope_clause(ModelAsset),
            col(ModelAsset.archived_at).is_(None),
        )
        .order_by(col(ModelAsset.name), col(ModelAsset.id))
    ).all()
    ready: list[ReadyEntityEncoder] = []
    for model in models:
        encoder = _ready_encoder_for_model(session, model=model)
        if encoder is not None:
            ready.append(encoder)
    if len(ready) > 1:
        raise ValueError("multiple ready Model Assets are marked as the default entity encoder")
    return ready[0] if ready else None


def ready_entity_encoder_for_deployment(
    session: Session,
    *,
    project_id: uuid.UUID,
    deployment_id: uuid.UUID,
) -> ReadyEntityEncoder | None:
    deployment = session.get(ModelDeployment, deployment_id)
    if (
        deployment is None
        or deployment.project_id != project_id
        or not scoped_row_visible(deployment)
    ):
        return None
    model = session.get(ModelAsset, deployment.model_id)
    if (
        model is None
        or model.project_id != project_id
        or model.archived_at is not None
        or not scoped_row_visible(model)
    ):
        return None
    release = session.get(ModelRelease, deployment.model_release_id)
    return _ready_encoder_for_release(session, model=model, release=release, deployment=deployment)


__all__ = [
    "ReadyEntityEncoder",
    "default_ready_entity_encoder",
    "ready_entity_encoder_for_deployment",
]
