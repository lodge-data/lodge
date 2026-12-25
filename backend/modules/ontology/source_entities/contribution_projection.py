"""Resolve one source contribution into the canonical entity table."""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any, Mapping

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.provenance.contributions import record_entity_document_contribution
from backend.core.ontology.provenance.properties import record_entity_property_provenance
from backend.core.ontology.registry.core import create_entity, merge_entity
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.modules.assets import AssetKind
from backend.modules.ontology.identity_resolution.person_types import (
    is_person_like_entity_type,
)
from backend.modules.ontology.projection.contract import (
    ProjectionContractError,
    ProjectionEnvelope,
    require_projection_envelope,
)
from backend.modules.ontology.source_entities.contribution_helpers import (
    CONTRIBUTION_STATUS_PROJECTED,
    ProjectedEntityContribution,
    _entity_output_properties,
)
from backend.modules.ontology.source_entities.identifier_guard import (
    hard_identifier_conflicts_entity,
    hard_identifier_matches_entity,
    repoint_identifier_claims_for_contribution,
)
from backend.modules.ontology.source_entities.reuse import (
    reusable_same_document_entity,
)


def project_source_entity_contribution(
    session: Session,
    *,
    contribution: OntologyEntityContribution,
    projection_envelope: ProjectionEnvelope | None,
    merge_with_entity_id: uuid.UUID | None = None,
    force_create: bool = False,
    source_document_id: uuid.UUID | None = None,
    confidence: float | None = None,
    emitter: Mapping[str, Any] | None = None,
) -> ProjectedEntityContribution:
    """Resolve one source contribution into the canonical entity table."""

    envelope = require_projection_envelope(projection_envelope)
    if contribution.project_id != envelope.project_id:
        raise ProjectionContractError(
            "projection envelope project_id does not match source contribution project_id"
        )
    if contribution.tenant_id != envelope.tenant_id:
        raise ProjectionContractError(
            "projection envelope tenant_id does not match source contribution tenant_id"
        )
    if contribution.source_asset_kind != envelope.source.asset_kind.value:
        raise ProjectionContractError(
            "projection envelope source kind does not match source contribution"
        )
    if contribution.source_asset_id != envelope.source.asset_id:
        raise ProjectionContractError(
            "projection envelope source id does not match source contribution"
        )
    if contribution.write_scope != envelope.write_scope:
        raise ProjectionContractError(
            "projection envelope write_scope does not match source contribution"
        )
    if contribution.canonical_entity_id is not None:
        entity = session.get(Entity, contribution.canonical_entity_id)
        if (
            entity is not None
            and entity.project_id == contribution.project_id
            and entity.tenant_id == contribution.tenant_id
            and entity.archived_at is None
        ):
            has_hard_identifier_conflict = hard_identifier_conflicts_entity(
                session,
                contribution=contribution,
                entity=entity,
            )
            if (
                contribution.status == CONTRIBUTION_STATUS_PROJECTED
                and not has_hard_identifier_conflict
            ):
                return ProjectedEntityContribution(
                    contribution=contribution,
                    entity=entity,
                    reused=True,
                )
            if merge_with_entity_id is None and not has_hard_identifier_conflict:
                merge_with_entity_id = entity.id

    effective_envelope = (
        replace(envelope, confidence=confidence) if confidence is not None else envelope
    )
    source_document_ref = str(source_document_id) if source_document_id is not None else ""
    entity = None
    if contribution.source_asset_kind == AssetKind.DOCUMENT.value:
        entity = reusable_same_document_entity(session, contribution)
    if entity is None and not force_create:
        entity = _resolve_target_entity(
            session,
            contribution,
            merge_with_entity_id=merge_with_entity_id,
        )
    created = False
    merged = False
    if entity is None:
        entity = create_entity(
            session=session,
            project_id=contribution.project_id,
            entity_type=contribution.entity_type,
            name=contribution.entity_name,
            properties=dict(contribution.entity_properties or {}),
            context=contribution.evidence_text or "",
            source_document_id=source_document_ref,
            projection_envelope=effective_envelope,
            # The contribution row is the record of this entity's inputs.
            record_creation=False,
        )
        created = True
    else:
        reprojecting_existing_contribution = (
            contribution.canonical_entity_id == entity.id
            and contribution.status != CONTRIBUTION_STATUS_PROJECTED
        )
        # Take the return value. Inside a project branch ``merge_entity``
        # forks an inherited Main entity, and the mention count, aliases and
        # properties land on that copy. Keeping the old local would point the
        # contribution, its document-contribution row and every property
        # provenance record below at the Main entity this branch no longer
        # reads.
        entity = merge_entity(
            session,
            entity=entity,
            new_name=contribution.entity_name,
            new_properties=dict(contribution.entity_properties or {}),
            new_context=contribution.evidence_text or "",
            source_document_id=source_document_ref,
            projection_envelope=effective_envelope,
            count_mention=not reprojecting_existing_contribution,
            contribution=contribution,
        )
        merged = True

    entity_document_contribution_id: uuid.UUID | None = None
    if source_document_id is not None:
        doc_contribution = record_entity_document_contribution(
            session,
            project_id=contribution.project_id,
            document_id=source_document_id,
            entity_id=entity.id,
            tenant_id=entity.tenant_id,
            mention_count=1,
            projection_envelope=effective_envelope,
        )
        if doc_contribution is not None:
            doc_contribution.source_locator = (
                contribution.source_locator or contribution.evidence_locator
            )
            session.add(doc_contribution)
        entity_document_contribution_id = (
            doc_contribution.id if doc_contribution is not None else None
        )

    _record_property_provenance(
        session,
        contribution=contribution,
        entity=entity,
        source_document_id=source_document_id,
        entity_document_contribution_id=entity_document_contribution_id,
        confidence=confidence,
        emitter=emitter,
        projection_envelope=effective_envelope,
    )
    contribution.canonical_entity_id = entity.id
    contribution.status = CONTRIBUTION_STATUS_PROJECTED
    contribution.output_locator = {
        "properties": _entity_output_properties(contribution.entity_properties)
    }
    session.add(contribution)
    repoint_identifier_claims_for_contribution(session, contribution=contribution, entity=entity)
    session.flush()
    return ProjectedEntityContribution(
        contribution=contribution,
        entity=entity,
        created=created,
        merged=merged,
    )


def _record_property_provenance(
    session: Session,
    *,
    contribution: OntologyEntityContribution,
    entity: Entity,
    source_document_id: uuid.UUID | None,
    entity_document_contribution_id: uuid.UUID | None,
    confidence: float | None,
    emitter: Mapping[str, Any] | None,
    projection_envelope: ProjectionEnvelope,
) -> None:
    source_kind = AssetKind(contribution.source_asset_kind)
    source_locator = contribution.evidence_locator or contribution.source_locator
    document_chunk_id = _document_chunk_id(source_locator) if source_document_id else None
    for property_name, value in {
        "canonical_name": contribution.entity_name,
        **dict(contribution.entity_properties or {}),
    }.items():
        if value in (None, ""):
            continue
        record_entity_property_provenance(
            session,
            project_id=contribution.project_id,
            entity_id=entity.id,
            property_name=property_name,
            value=value,
            source_kind=source_kind,
            source_id=contribution.source_asset_id,
            source_locator=source_locator,
            tenant_id=contribution.tenant_id,
            document_id=source_document_id,
            document_chunk_id=document_chunk_id,
            entity_document_contribution_id=entity_document_contribution_id,
            confidence=confidence,
            emitter=dict(emitter or {}),
            projection_envelope=projection_envelope,
        )


def _resolve_target_entity(
    session: Session,
    contribution: OntologyEntityContribution,
    *,
    merge_with_entity_id: uuid.UUID | None,
) -> Entity | None:
    if merge_with_entity_id is not None:
        entity = session.get(Entity, merge_with_entity_id)
        if entity is None or not _entity_matches_contribution(entity, contribution):
            raise ProjectionContractError("merge target does not belong to contribution project")
        if hard_identifier_conflicts_entity(session, contribution=contribution, entity=entity):
            raise ProjectionContractError(
                "merge target has conflicting entity-unique identifier claims"
            )
        if not _document_merge_target_allowed(session, contribution=contribution, entity=entity):
            raise ProjectionContractError(
                "document entity projection cannot merge across source documents "
                "without a matching hard identifier"
            )
        return entity
    stmt = (
        select(Entity)
        .where(col(Entity.project_id) == contribution.project_id)
        .where(col(Entity.entity_type) == contribution.entity_type)
        .where(func.lower(Entity.canonical_name) == contribution.entity_name.lower())
        .where(col(Entity.archived_at).is_(None))
        .order_by(col(Entity.created_at).asc(), col(Entity.id).asc())
    )
    if contribution.tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == contribution.tenant_id)
    for entity in session.scalars(stmt):
        if hard_identifier_conflicts_entity(session, contribution=contribution, entity=entity):
            continue
        if (
            contribution.source_asset_kind == AssetKind.DOCUMENT.value
            and not hard_identifier_matches_entity(
                session,
                contribution=contribution,
                entity=entity,
            )
        ):
            continue
        return entity
    return None


def _entity_matches_contribution(
    entity: Entity | None,
    contribution: OntologyEntityContribution,
) -> bool:
    return (
        entity is not None
        and entity.project_id == contribution.project_id
        and entity.tenant_id == contribution.tenant_id
    )


def _document_merge_target_allowed(
    session: Session,
    *,
    contribution: OntologyEntityContribution,
    entity: Entity,
) -> bool:
    if contribution.source_asset_kind != AssetKind.DOCUMENT.value:
        return True
    if entity.id == contribution.canonical_entity_id:
        # Re-projecting a refreshed contribution onto its own previous entity
        # is an idempotent same-cluster update, not a cross-mention merge, so
        # the person-like restriction below must not wedge it.
        return True
    if hard_identifier_matches_entity(session, contribution=contribution, entity=entity):
        return True
    return (
        entity.source_asset_kind == AssetKind.DOCUMENT.value
        and entity.source_asset_id == contribution.source_asset_id
        and entity.write_scope == contribution.write_scope
        and entity.entity_type == contribution.entity_type
        and entity.canonical_name.strip().lower() == contribution.entity_name.strip().lower()
        and not is_person_like_entity_type(contribution.entity_type)
    )


def _document_chunk_id(locator: Mapping[str, Any] | None) -> uuid.UUID | None:
    if not locator:
        return None
    raw = locator.get("chunk_id")
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None
