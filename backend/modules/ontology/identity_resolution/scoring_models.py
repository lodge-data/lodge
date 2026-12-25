"""Project Model Assets eligible for the configured resolution scorer lane."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.core.enterprise_hooks import LODGE_AI_DISABLED_DETAIL, lodge_ai_scoring_entitled
from backend.core.ontology.branch_scope import branch_scope_clause, scoped_row_visible
from backend.models.modeling.cards import ModelCardRevision
from backend.models.modeling.lifecycle import ModelAsset, ModelRelease, ModelVersion
from backend.models.modeling.serving import ModelDeployment
from backend.modules.modeling.publication_access import deployment_publication, publication_ready
from backend.modules.modeling.serving_runtimes import ServingRuntimeError, runtime_for_model


@dataclass(frozen=True)
class ReadyResolutionModel:
    model_id: uuid.UUID
    display_name: str
    render_version: int
    served_model_id: str
    model_version_id: uuid.UUID
    deployment_id: uuid.UUID
    model_card_id: uuid.UUID
    is_default: bool


#: The governed rows a configured-model contract pins, by their metadata key.
RESOLUTION_MODEL_ID_KEYS = {
    "model_id": "learned_scorer_model_asset_id",
    "model_version_id": "learned_scorer_model_version_id",
    "deployment_id": "learned_scorer_deployment_id",
    "model_card_id": "learned_scorer_model_card_id",
}


def resolution_model_metadata(model: ReadyResolutionModel) -> dict[str, Any]:
    """Return the complete governed contract pin for one selectable model."""

    return {
        "resolution_scoring_method": "configured_model",
        "learned_scorer_display_name": model.display_name,
        "learned_scorer_model_asset_id": str(model.model_id),
        "learned_scorer_served_model_id": model.served_model_id,
        "learned_scorer_model_version_id": str(model.model_version_id),
        "learned_scorer_deployment_id": str(model.deployment_id),
        "learned_scorer_model_card_id": str(model.model_card_id),
        "learned_scorer_render_version": model.render_version,
    }


def _resolution_policy(model: ModelAsset) -> dict[str, Any]:
    value = (model.release_policy or {}).get("resolution_scorer")
    return value if isinstance(value, dict) else {}


def _azure_app_hostname(value: str | None) -> str | None:
    hostname = str(value or "").strip().lower().rstrip(".")
    if not hostname.endswith(".azurecontainerapps.io") or "/" in hostname:
        return None
    return hostname


def _m3_runtime(model: ModelAsset, version: ModelVersion) -> bool:
    try:
        return runtime_for_model(model, version).key == "lodge_m3_resolver"
    except ServingRuntimeError:
        return False


def list_ready_resolution_models(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> list[ReadyResolutionModel]:
    """Return approved, carded Model Assets with a healthy governed deployment."""

    models = session.exec(
        select(ModelAsset).where(
            ModelAsset.project_id == project_id,
            branch_scope_clause(ModelAsset),
            col(ModelAsset.archived_at).is_(None),
        )
    ).all()
    if not models:
        return []
    model_ids = [model.id for model in models]
    releases = session.exec(
        select(ModelRelease).where(
            col(ModelRelease.model_id).in_(model_ids),
            branch_scope_clause(ModelRelease),
            col(ModelRelease.superseded_at).is_(None),
        )
    ).all()
    if not releases:
        return []
    release_ids = [release.id for release in releases]
    version_ids = [release.model_version_id for release in releases]
    versions = {
        version.id: version
        for version in session.exec(
            select(ModelVersion).where(
                col(ModelVersion.id).in_(version_ids),
                branch_scope_clause(ModelVersion),
                ModelVersion.state == "approved",
            )
        ).all()
    }
    deployments = session.exec(
        select(ModelDeployment)
        .where(
            col(ModelDeployment.model_release_id).in_(release_ids),
            branch_scope_clause(ModelDeployment),
            ModelDeployment.status == "ready",
        )
        .order_by(col(ModelDeployment.provisioned_at).desc())
    ).all()
    deployments_by_release: dict[uuid.UUID, ModelDeployment] = {}
    for deployment in deployments:
        deployments_by_release.setdefault(deployment.model_release_id, deployment)
    cards = session.exec(
        select(ModelCardRevision)
        .where(
            col(ModelCardRevision.model_version_id).in_(version_ids),
            branch_scope_clause(ModelCardRevision),
            ModelCardRevision.review_status == "approved",
        )
        .order_by(col(ModelCardRevision.revision).desc())
    ).all()
    cards_by_version: dict[uuid.UUID, ModelCardRevision] = {}
    for card in cards:
        if card.model_version_id is not None:
            cards_by_version.setdefault(card.model_version_id, card)
    releases_by_model_channel = {
        (release.model_id, release.channel): release for release in releases
    }

    ready: list[ReadyResolutionModel] = []
    for model in models:
        policy = _resolution_policy(model)
        if policy.get("enabled") is not True:
            continue
        policy_model_id = str(policy.get("served_model_id") or "").strip()
        try:
            policy_render_version = int(policy.get("render_version") or 0)
        except (TypeError, ValueError):
            continue
        if not policy_model_id or policy_render_version < 1:
            continue
        channel = str(policy.get("channel") or "production").strip()
        release = releases_by_model_channel.get((model.id, channel))
        if (
            release is None
            or release.tenant_id != model.tenant_id
            or release.project_id != model.project_id
            or release.project_branch_id != model.project_branch_id
            or release.channel != channel
        ):
            continue
        version = versions.get(release.model_version_id)
        if (
            version is None
            or version.tenant_id != model.tenant_id
            or version.project_id != model.project_id
            or version.model_id != model.id
            or version.project_branch_id != model.project_branch_id
            or not _m3_runtime(model, version)
        ):
            continue
        selected_deployment = deployments_by_release.get(release.id)
        if (
            selected_deployment is None
            or selected_deployment.tenant_id != model.tenant_id
            or selected_deployment.project_id != model.project_id
            or selected_deployment.model_id != model.id
            or selected_deployment.model_version_id != version.id
            or selected_deployment.project_branch_id != model.project_branch_id
            or _azure_app_hostname(selected_deployment.provider_fqdn) is None
            or not publication_ready(session, selected_deployment.id)
        ):
            continue
        if not _resolution_entitled(session, selected_deployment):
            continue
        selected_card = cards_by_version.get(version.id)
        if (
            selected_card is None
            or selected_card.tenant_id != model.tenant_id
            or selected_card.project_id != model.project_id
            or selected_card.model_id != model.id
            or selected_card.project_branch_id != model.project_branch_id
        ):
            continue
        ready.append(
            ReadyResolutionModel(
                model_id=model.id,
                display_name=model.name,
                render_version=policy_render_version,
                served_model_id=policy_model_id,
                model_version_id=version.id,
                deployment_id=selected_deployment.id,
                model_card_id=selected_card.id,
                is_default=policy.get("default") is True,
            )
        )
    return sorted(
        ready,
        key=lambda item: (not item.is_default, item.display_name.casefold(), str(item.model_id)),
    )


def validate_resolution_model_selection(
    session: Session,
    *,
    project_id: uuid.UUID,
    metadata: dict[str, Any],
) -> None:
    """Reject configured-model metadata that is not backed by governed rows."""

    if metadata.get("resolution_scoring_method") != "configured_model":
        return
    try:
        ids = {
            name: uuid.UUID(str(metadata.get(key) or ""))
            for name, key in RESOLUTION_MODEL_ID_KEYS.items()
        }
    except ValueError as exc:
        raise ValueError("configured resolution model has an invalid governed identifier") from exc
    model = session.get(ModelAsset, ids["model_id"])
    if (
        model is None
        or model.project_id != project_id
        or model.archived_at is not None
        or not scoped_row_visible(model)
    ):
        raise ValueError("configured resolution Model Asset is not available in this project")
    policy = _resolution_policy(model)
    served_model_id = str(metadata.get("learned_scorer_served_model_id") or "").strip()
    try:
        render_version = int(metadata.get("learned_scorer_render_version") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("configured resolution model has an invalid render version") from exc
    try:
        policy_render_version = int(policy.get("render_version") or 0)
    except (TypeError, ValueError):
        policy_render_version = 0
    if (
        policy.get("enabled") is not True
        or str(policy.get("served_model_id") or "").strip() != served_model_id
        or policy_render_version != render_version
    ):
        raise ValueError("configured resolution model does not match its Model Asset policy")
    version = session.get(ModelVersion, ids["model_version_id"])
    if (
        version is None
        or version.tenant_id != model.tenant_id
        or version.project_id != project_id
        or version.model_id != model.id
        or version.state != "approved"
        or not scoped_row_visible(version)
    ):
        raise ValueError("configured resolution model version is not approved")
    if not _m3_runtime(model, version):
        raise ValueError("configured resolution model is not a Lodge M3 runtime")
    deployment = session.get(ModelDeployment, ids["deployment_id"])
    if (
        deployment is None
        or deployment.tenant_id != model.tenant_id
        or deployment.project_id != project_id
        or deployment.model_id != model.id
        or deployment.model_version_id != version.id
        or deployment.status != "ready"
        or _azure_app_hostname(deployment.provider_fqdn) is None
        or not scoped_row_visible(deployment)
        or not publication_ready(session, deployment.id)
    ):
        raise ValueError("configured resolution model deployment is not ready")
    if not _resolution_entitled(session, deployment):
        raise ValueError(LODGE_AI_DISABLED_DETAIL)
    release = session.get(ModelRelease, deployment.model_release_id)
    if (
        release is None
        or release.tenant_id != model.tenant_id
        or release.project_id != project_id
        or release.model_id != model.id
        or release.model_version_id != version.id
        or release.channel != str(policy.get("channel") or "production").strip()
        or release.superseded_at is not None
        or not scoped_row_visible(release)
    ):
        raise ValueError("configured resolution model release is not active")
    card = session.get(ModelCardRevision, ids["model_card_id"])
    if (
        card is None
        or card.tenant_id != model.tenant_id
        or card.project_id != project_id
        or card.model_id != model.id
        or card.model_version_id != version.id
        or card.review_status != "approved"
        or not scoped_row_visible(card)
    ):
        raise ValueError("configured resolution model card is not approved")


def _resolution_entitled(session: Session, deployment: ModelDeployment) -> bool:
    if lodge_ai_scoring_entitled():
        return True
    publication = deployment_publication(session, deployment.id)
    return publication is not None and publication.role == "resolution_scorer"


def resolution_scorer_url(
    session: Session,
    *,
    project_id: uuid.UUID,
    metadata: dict[str, Any],
) -> str | None:
    """Resolve a contract-pinned scorer to its governed Azure deployment URL."""

    if metadata.get("resolution_scoring_method") != "configured_model":
        return None
    validate_resolution_model_selection(session, project_id=project_id, metadata=metadata)
    try:
        deployment_id = uuid.UUID(str(metadata.get("learned_scorer_deployment_id") or ""))
    except ValueError:
        return None
    deployment = session.get(ModelDeployment, deployment_id)
    if (
        deployment is None
        or deployment.project_id != project_id
        or deployment.status != "ready"
        or not deployment.provider_fqdn
        or not scoped_row_visible(deployment)
    ):
        return None
    hostname = _azure_app_hostname(deployment.provider_fqdn)
    if hostname is None:
        return None
    return f"https://{hostname}"


__all__ = [
    "RESOLUTION_MODEL_ID_KEYS",
    "ReadyResolutionModel",
    "list_ready_resolution_models",
    "resolution_model_metadata",
    "resolution_scorer_url",
    "validate_resolution_model_selection",
]
