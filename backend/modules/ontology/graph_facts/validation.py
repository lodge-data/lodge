"""Validation and normalization helpers for graph fact proposals."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlmodel import Session, col

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_RELATIONSHIP,
    GRAPH_FACT_KINDS,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets import AssetKind, get_kind, model_for
from backend.modules.ontology.graph_facts.keys import stable_graph_fact_proposal_key
from backend.modules.ontology.graph_facts.types import InvalidGraphFactProposalError


def validate_relationship_target(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    from_entity_id: uuid.UUID | None,
    to_entity_id: uuid.UUID | None,
    relationship_type: str | None,
) -> None:
    require_entity(
        session,
        require_uuid(from_entity_id, "from_entity_id"),
        tenant_id=tenant_id,
        project_id=project_id,
        role="from",
    )
    require_entity(
        session,
        require_uuid(to_entity_id, "to_entity_id"),
        tenant_id=tenant_id,
        project_id=project_id,
        role="to",
    )
    nonempty(relationship_type, "relationship_type", max_length=64)


def require_entity(
    session: Session,
    entity_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    role: str,
) -> Entity:
    entity = visible_scoped_row_or_none(session, Entity, entity_id)
    if (
        entity is None
        or entity.project_id != project_id
        or (entity.tenant_id is not None and entity.tenant_id != tenant_id)
    ):
        raise InvalidGraphFactProposalError(
            f"{role} entity does not belong to this project and tenant"
        )
    return entity


def normalize_source(
    *,
    source_asset_kind: AssetKind | str | None,
    source_locator: Mapping[str, Any] | None,
) -> tuple[AssetKind | None, dict[str, Any] | None]:
    if source_asset_kind is None:
        return None, None
    kind = (
        source_asset_kind
        if isinstance(source_asset_kind, AssetKind)
        else AssetKind(str(source_asset_kind))
    )
    return kind, validate_asset_locator(kind, source_locator, role="proposal source_locator")


def normalize_evidence_locator(
    *,
    source_kind: AssetKind | None,
    evidence_locator: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    if source_kind is None:
        return None if evidence_locator in (None, {}) else dict(evidence_locator or {})
    return validate_asset_locator(
        source_kind,
        evidence_locator,
        role="proposal evidence_locator",
    )


def source_projection_run(
    session: Session,
    *,
    projection_run_id: uuid.UUID | None,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> OntologyProjectionRun | None:
    if projection_run_id is None:
        return None
    run = session.get(OntologyProjectionRun, projection_run_id)
    if run is None or run.project_id != project_id or run.tenant_id != tenant_id:
        raise InvalidGraphFactProposalError(
            "projection_run_id does not belong to this project and tenant"
        )
    return run


def default_proposal_source_id(
    *,
    fact_kind: str,
    target_entity_id: uuid.UUID | None,
    from_entity_id: uuid.UUID | None,
) -> uuid.UUID:
    if fact_kind == GRAPH_FACT_KIND_RELATIONSHIP:
        return require_uuid(from_entity_id, "from_entity_id")
    return require_uuid(target_entity_id, "target_entity_id")


def validate_source_asset(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    source_kind: AssetKind,
    source_asset_id: uuid.UUID,
) -> None:
    if source_kind == AssetKind.ENTITY:
        require_entity(
            session,
            source_asset_id,
            tenant_id=tenant_id,
            project_id=project_id,
            role="source",
        )
        return

    module = get_kind(source_kind)
    if not module.is_project_scoped:
        raise InvalidGraphFactProposalError("source_asset_kind is not project-scoped")
    model = model_for(source_kind)
    asset = session.get(model, source_asset_id)
    asset_project_id = getattr(asset, "project_id", None) if asset is not None else None
    asset_tenant_id = getattr(asset, "tenant_id", None) if asset is not None else None
    if (
        asset is None
        or asset_project_id != project_id
        or (asset_tenant_id is not None and asset_tenant_id != tenant_id)
    ):
        raise InvalidGraphFactProposalError(
            "source asset does not belong to this project and tenant"
        )


def default_proposal_write_scope(projector_id: str, proposal_key: str) -> str:
    scope_key = stable_graph_fact_proposal_key(
        {
            "projector_id": projector_id,
            "proposal_key": proposal_key,
        }
    )
    return f"{projector_id}:proposal:{scope_key}"


def validate_fact_kind(value: str) -> str:
    text = str(value or "").strip()
    if text not in GRAPH_FACT_KINDS:
        raise InvalidGraphFactProposalError(
            f"fact_kind must be one of {sorted(GRAPH_FACT_KINDS)!r}"
        )
    return text


def validate_confidence(value: float | None) -> None:
    if value is not None and not 0 <= float(value) <= 1:
        raise InvalidGraphFactProposalError("confidence must be between 0 and 1")


def require_uuid(value: uuid.UUID | None, field_name: str) -> uuid.UUID:
    if value is None:
        raise InvalidGraphFactProposalError(f"{field_name} is required")
    return uuid.UUID(str(value))


def nonempty(value: str | None, field_name: str, *, max_length: int) -> str:
    text = str(value or "").strip()
    if not text:
        raise InvalidGraphFactProposalError(f"{field_name} is required")
    if len(text) > max_length:
        raise InvalidGraphFactProposalError(f"{field_name} must be at most {max_length} characters")
    return text


def clean_optional(value: str | None, *, max_length: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > max_length:
        raise InvalidGraphFactProposalError(f"value must be at most {max_length} characters")
    return text


def bounded_text(value: str | None, *, max_length: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text[:max_length] or None


def tenant_filter(stmt, model, tenant_id: uuid.UUID | None):
    if tenant_id is None:
        return stmt.where(col(model.tenant_id).is_(None))
    return stmt.where(col(model.tenant_id) == tenant_id)


__all__ = [
    "bounded_text",
    "clean_optional",
    "default_proposal_source_id",
    "default_proposal_write_scope",
    "nonempty",
    "normalize_evidence_locator",
    "normalize_source",
    "require_entity",
    "require_uuid",
    "source_projection_run",
    "tenant_filter",
    "validate_confidence",
    "validate_fact_kind",
    "validate_relationship_target",
    "validate_source_asset",
]
