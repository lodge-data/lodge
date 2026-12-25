"""Projection helpers for document-declared ontology relationships."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from typing import Any, Mapping

from sqlmodel import Session

from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    AssetSelection,
    ProjectionContractError,
    ProjectionEnvelope,
    require_projection_envelope,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY,
    stable_relationship_contribution_key,
)
from backend.modules.ontology.relationship_contributions.service import (
    upsert_relationship_contribution,
)
from backend.modules.ontology.relationship_core import (
    project_relationship_definitions,
    resolve_predicate,
)


@dataclass(frozen=True)
class ProjectedDocumentRelationship:
    """Canonical edge plus source contribution produced from a document assertion."""

    relationship: EntityRelationship
    contribution: OntologyRelationshipContribution


def document_relationship_projector_id(document_id: uuid.UUID | str) -> str:
    """Return the concrete projector id for relationships declared by one document."""

    return f"{DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY}:{document_id}"


def document_relationship_write_scope(document_id: uuid.UUID | str) -> str:
    """Return the stale-cleanup scope for document-declared relationship assertions."""

    return f"{DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY}:document:{document_id}"


def project_document_declared_relationship(
    session: Session,
    *,
    project_id: uuid.UUID,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
    relationship_type: str,
    relationship_properties: Mapping[str, Any] | None = None,
    evidence_locator: Mapping[str, Any] | None = None,
    evidence_summary: str | None = None,
    projection_envelope: ProjectionEnvelope | None = None,
    relationship_definitions: list[RelationshipTypeDefinition] | None = None,
) -> ProjectedDocumentRelationship:
    """Write one document-backed relationship through the shared contribution model.

    The surface predicate is resolved into the project's governed
    ``RelationshipTypeDefinition`` vocabulary: a match (by normalized
    name or curated alias) canonicalizes the stored ``relationship_type``
    so surface variants dedup together; an unmapped predicate is rejected
    before it can poison the canonical graph. Projects with no governed
    vocabulary are pure pass-through for legacy compatibility. Pass
    ``relationship_definitions`` to avoid reloading them per relationship.
    """

    envelope = require_projection_envelope(projection_envelope)
    if envelope.project_id != project_id:
        raise ProjectionContractError(
            "document relationship project_id must match the projection envelope"
        )
    if envelope.source.asset_kind != AssetKind.DOCUMENT:
        raise ProjectionContractError(
            "document-declared relationship projection requires a document source"
        )
    if not envelope.projector_id.startswith(f"{DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY}:"):
        raise ProjectionContractError(
            "document-declared relationship projection requires the document relationship projector"
        )
    relationship_envelope = _relationship_envelope(envelope, evidence_locator)

    definitions = (
        relationship_definitions
        if relationship_definitions is not None
        else project_relationship_definitions(session, project_id=project_id)
    )
    governed_type, resolution_tag = _resolve_predicate_type(
        definitions, relationship_type
    )

    properties = dict(relationship_properties or {})
    if resolution_tag is not None:
        properties["__predicate_resolution__"] = resolution_tag
    relationship = create_relationship(
        session,
        project_id,
        from_entity_id,
        to_entity_id,
        governed_type,
        properties=properties,
        projection_envelope=relationship_envelope,
    )
    if properties:
        relationship.properties = {**(relationship.properties or {}), **properties}
        session.add(relationship)
        session.flush()
    contribution = upsert_relationship_contribution(
        session,
        project_id=project_id,
        relationship=relationship,
        contribution_key=stable_relationship_contribution_key(
            projector_key=DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY,
            source_scope={
                "document_id": str(relationship_envelope.source.asset_id),
                "source_locator": relationship_envelope.source.locator or {},
                "evidence_locator": dict(evidence_locator or {}),
                "evidence_summary": evidence_summary or "",
            },
            relationship_type=governed_type,
            from_entity_id=from_entity_id,
            to_entity_id=to_entity_id,
        ),
        relationship_type=governed_type,
        from_entity_id=from_entity_id,
        to_entity_id=to_entity_id,
        relationship_properties=properties,
        source_locator=relationship_envelope.source.locator,
        evidence_locator=evidence_locator,
        evidence_summary=evidence_summary,
        projection_envelope=relationship_envelope,
    )
    return ProjectedDocumentRelationship(
        relationship=relationship,
        contribution=contribution,
    )


def _resolve_predicate_type(
    definitions: list[RelationshipTypeDefinition],
    surface: str,
) -> tuple[str, dict[str, str] | None]:
    """Resolve a surface predicate; return (stored_type, audit_tag).

    Pass-through with no tag when the project has no governed vocabulary,
    so undefined-vocabulary projects are unaffected. With a vocabulary:
    canonicalize on a name/alias match (tagging the surface→governed
    change), or reject the unmapped predicate before it creates an
    undefined canonical relationship type.
    """

    if not definitions:
        return surface, None
    resolution = resolve_predicate(definitions, surface)
    if resolution.type_name and resolution.outcome in (
        "resolved",
        "resolved_via_alias",
    ):
        if resolution.type_name == surface:
            return surface, None  # already canonical
        return resolution.type_name, {
            "surface": surface,
            "governed_type": resolution.type_name,
            "outcome": resolution.outcome,
        }
    raise ProjectionContractError(
        "document-declared relationship predicate "
        f"{surface!r} is not in this project's governed relationship vocabulary"
    )


def _relationship_envelope(
    envelope: ProjectionEnvelope,
    evidence_locator: Mapping[str, Any] | None,
) -> ProjectionEnvelope:
    if evidence_locator is None:
        return envelope
    return replace(
        envelope,
        source=AssetSelection(
            asset_kind=envelope.source.asset_kind,
            asset_id=envelope.source.asset_id,
            locator=dict(evidence_locator),
            materialization_id=envelope.source.materialization_id,
        ),
    )


__all__ = [
    "DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY",
    "ProjectedDocumentRelationship",
    "document_relationship_projector_id",
    "document_relationship_write_scope",
    "project_document_declared_relationship",
]
