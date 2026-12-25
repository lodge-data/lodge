"""Shared ontology read model for graph consumers.

The write side keeps canonical relationships, source contributions, review
proposals, and projection envelopes in separate tables. Product surfaces should
not rebuild those concepts independently. This module is the read-side contract
for relationship-bearing graph consumers.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_RELATIONSHIP,
    OntologyGraphFactProposal,
)
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.modules.ontology.read_models.endpoint_entities import entities_by_id as _entities_by_id
from backend.modules.ontology.read_models.metadata import (
    RELATIONSHIP_FRESHNESS_FRESH,
    RELATIONSHIP_FRESHNESS_STALE,
    RELATIONSHIP_FRESHNESS_UNBACKED,
    shared_metadata,
)
from backend.modules.ontology.read_models.relationship_hydration import (
    relationship_evidence_by_id,
)
from backend.modules.ontology.read_models.revision import (
    CanonicalRelationshipRow,
    canonical_endpoint_ids_for_relationship,
    canonical_entity_id_for_entity,
)
from backend.modules.ontology.record_rendering import render_relationships
from backend.modules.permissions.data_access.rules import AccessOperation


def relationship_read_model(
    session: Session,
    relationship: EntityRelationship,
    *,
    operation: AccessOperation = "read",
    current_entity_id: uuid.UUID | None = None,
    include_evidence: bool = True,
    include_proposals: bool = True,
) -> dict[str, Any] | None:
    """Return the canonical public read shape for one relationship.

    ``relationship`` was read on the caller's governed session, so row-level
    security already admitted it and withheld its protected values. Returns
    ``None`` when ``operation`` (or a public read) refuses the edge as a whole;
    callers answer exactly as for a missing relationship.
    """

    rendered = render_relationships(
        session, relationship.project_id, [relationship], operation=operation
    )
    if not rendered:
        return None
    endpoint_context = _endpoint_context(
        session,
        relationship,
        current_entity_id=current_entity_id,
        operation=operation,
    )
    evidence = (
        relationship_evidence_by_id(session, [relationship]).get(relationship.id, [])
        if include_evidence
        else []
    )
    proposals = _relationship_proposals(session, relationship) if include_proposals else []
    return _serialize_relationship(
        relationship,
        rendered=rendered[0],
        endpoint_context=endpoint_context,
        evidence_rows=evidence,
        proposal_rows=proposals,
    )


def relationship_read_models_for_entity(
    session: Session,
    entity_id: uuid.UUID,
    *,
    operation: AccessOperation = "read",
    limit: int = 250,
) -> list[dict[str, Any]]:
    """Return canonical relationship rows for an entity detail surface.

    The query fetches endpoint entities and contribution evidence in batches so
    profile, network, and chat surfaces can use the same shape without adding a
    per-relationship query loop. Access is the caller's: row-level security on
    the governed session plus ``operation``'s requirements.
    """

    from backend.modules.ontology.read_models.entity_windows import (
        relationship_read_model_window_for_entity,
    )

    return relationship_read_model_window_for_entity(
        session, entity_id, operation=operation, limit=limit
    ).rows


def relationship_graph_metadata_lookup(
    session: Session,
    relationships: Sequence[EntityRelationship],
) -> dict[str, dict[str, Any]]:
    """Return graph-safe metadata keyed by relationship id string."""

    evidence_by_relationship = relationship_evidence_by_id(session, relationships)
    out: dict[str, dict[str, Any]] = {}
    for relationship in relationships:
        evidence_rows = evidence_by_relationship.get(relationship.id, [])
        out[str(relationship.id)] = shared_metadata(
            relationship,
            evidence_rows=evidence_rows,
            proposal_rows=[],
        )
    return out


def relationship_dataframe_row(
    relationship: EntityRelationship,
    *,
    rendered: Mapping[str, Any],
    metadata: Mapping[str, Any],
) -> dict[str, Any]:
    """Return the kernel DataFrame row for one relationship.

    ``rendered`` must come from ``record_rendering.render_relationships`` for the
    operation the kernel performs, so its properties are exactly the values that
    operation may disclose: a DataFrame row lands where nothing re-checks it.
    """

    source_raw = metadata.get("source")
    lineage_raw = metadata.get("lineage")
    freshness_raw = metadata.get("freshness")
    locators_raw = metadata.get("locators")
    source: Mapping[str, Any] = source_raw if isinstance(source_raw, Mapping) else {}
    lineage: Mapping[str, Any] = lineage_raw if isinstance(lineage_raw, Mapping) else {}
    freshness: Mapping[str, Any] = freshness_raw if isinstance(freshness_raw, Mapping) else {}
    locators: Mapping[str, Any] = locators_raw if isinstance(locators_raw, Mapping) else {}
    return {
        "id": str(rendered.get("id")),
        "from_entity_id": str(rendered.get("from_entity_id")),
        "to_entity_id": str(rendered.get("to_entity_id")),
        "relationship_type": rendered.get("relationship_type"),
        "properties": dict(rendered.get("properties") or {}),
        "source_chunk_id": (
            str(rendered.get("source_chunk_id")) if rendered.get("source_chunk_id") else None
        ),
        "confidence": metadata.get("confidence"),
        "review_status": metadata.get("review_status"),
        "freshness_status": freshness.get("status"),
        "source_asset_kind": source.get("asset_kind"),
        "source_asset_id": source.get("asset_id"),
        "projection_run_id": lineage.get("projection_run_id"),
        "projector_id": lineage.get("projector_id"),
        "write_scope": lineage.get("write_scope"),
        "source_locator": locators.get("source"),
        "output_locator": locators.get("output"),
        "evidence_count": metadata.get("evidence_count", 0),
        "created_at": relationship.created_at,
        "valid_from": rendered.get("valid_from"),
        "valid_to": rendered.get("valid_to"),
    }


def relationship_graph_edge_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    """Extract read-model fields from a NetworkX edge attrs dict."""

    payload: dict[str, Any] = {}
    for key in (
        "confidence",
        "review_status",
        "source_kind",
        "evidence_count",
        "freshness",
        "lineage",
        "locators",
        "evidence",
        "review",
    ):
        if key in data:
            payload[key] = data[key]
    if "source" in data:
        payload["relationship_source"] = data["source"]
    return payload


def _serialize_relationship(
    relationship: EntityRelationship,
    *,
    rendered: Mapping[str, Any],
    endpoint_context: Mapping[str, Any],
    evidence_rows: Sequence[OntologyRelationshipContribution],
    proposal_rows: Sequence[OntologyGraphFactProposal],
) -> dict[str, Any]:
    """The read shape of an admitted relationship.

    ``rendered`` is the edge after ``record_rendering`` admitted it: readable
    protected values rejoined, the operation's refused fields removed.
    """

    metadata = shared_metadata(
        relationship,
        evidence_rows=evidence_rows,
        proposal_rows=proposal_rows,
    )
    return {
        "id": str(relationship.id),
        "from_entity_id": str(relationship.from_entity_id),
        "to_entity_id": str(relationship.to_entity_id),
        "relationship_type": rendered.get("relationship_type"),
        "properties": dict(rendered.get("properties") or {}),
        "valid_from": rendered.get("valid_from"),
        "valid_to": rendered.get("valid_to"),
        **endpoint_context,
        **metadata,
    }


def _endpoint_context(
    session: Session,
    relationship: EntityRelationship,
    *,
    current_entity_id: uuid.UUID | None,
    operation: AccessOperation,
) -> dict[str, Any]:
    canonical_from_id, canonical_to_id = canonical_endpoint_ids_for_relationship(
        session,
        relationship,
    )
    # The single-relationship read reaches the same briefs as the window through
    # the same governed loader, so an endpoint the caller cannot read (or the
    # operation refuses) is never named.
    endpoints = _entities_by_id(session, {canonical_from_id, canonical_to_id}, operation=operation)
    source = endpoints.get(canonical_from_id)
    target = endpoints.get(canonical_to_id)
    current_canonical_id = (
        canonical_entity_id_for_entity(session, current_entity_id)
        if current_entity_id is not None
        else None
    )
    return _endpoint_context_from_entities(
        relationship,
        canonical_row=CanonicalRelationshipRow(
            relationship_id=relationship.id,
            canonical_from_entity_id=canonical_from_id,
            canonical_to_entity_id=canonical_to_id,
        ),
        source=source,
        target=target,
        current_canonical_entity_id=current_canonical_id,
    )


def _endpoint_context_from_entities(
    relationship: EntityRelationship,
    *,
    canonical_row: CanonicalRelationshipRow,
    source: Entity | None,
    target: Entity | None,
    current_canonical_entity_id: uuid.UUID | None,
) -> dict[str, Any]:
    context: dict[str, Any] = {
        "from_entity_id": str(canonical_row.canonical_from_entity_id),
        "to_entity_id": str(canonical_row.canonical_to_entity_id),
        "from_entity": _entity_brief(source),
        "to_entity": _entity_brief(target),
    }
    if relationship.from_entity_id != canonical_row.canonical_from_entity_id:
        context["raw_from_entity_id"] = str(relationship.from_entity_id)
    if relationship.to_entity_id != canonical_row.canonical_to_entity_id:
        context["raw_to_entity_id"] = str(relationship.to_entity_id)
    if current_canonical_entity_id is None:
        return context
    if current_canonical_entity_id == canonical_row.canonical_from_entity_id and target is not None:
        context.update(
            {
                "direction": "outgoing",
                "entity_id": str(target.id),
                "entity_name": _entity_name(target),
                "entity_type": target.entity_type,
                "entity_project_id": str(target.project_id),
            }
        )
    elif current_canonical_entity_id == canonical_row.canonical_to_entity_id and source is not None:
        context.update(
            {
                "direction": "incoming",
                "entity_id": str(source.id),
                "entity_name": _entity_name(source),
                "entity_type": source.entity_type,
                "entity_project_id": str(source.project_id),
            }
        )
    return context


def _entity_brief(entity: Entity | None) -> dict[str, Any] | None:
    if entity is None:
        return None
    return {"id": str(entity.id), "name": _entity_name(entity), "entity_type": entity.entity_type}


def _entity_name(entity: Entity) -> str:
    """The endpoint's label; the governed loader already admitted the endpoint."""

    return entity.canonical_name


def _relationship_proposals(
    session: Session,
    relationship: EntityRelationship,
    *,
    limit: int = 25,
) -> list[OntologyGraphFactProposal]:
    """Return proposal rows that address a canonical relationship."""

    stmt = (
        select(OntologyGraphFactProposal)
        .where(col(OntologyGraphFactProposal.project_id) == relationship.project_id)
        .where(col(OntologyGraphFactProposal.fact_kind) == GRAPH_FACT_KIND_RELATIONSHIP)
        .where(
            or_(
                col(OntologyGraphFactProposal.relationship_id) == relationship.id,
                (
                    (col(OntologyGraphFactProposal.from_entity_id) == relationship.from_entity_id)
                    & (col(OntologyGraphFactProposal.to_entity_id) == relationship.to_entity_id)
                    & (
                        col(OntologyGraphFactProposal.relationship_type)
                        == relationship.relationship_type
                    )
                ),
            )
        )
        .order_by(col(OntologyGraphFactProposal.created_at).desc())
        .limit(limit)
    )
    if relationship.tenant_id is None:
        stmt = stmt.where(col(OntologyGraphFactProposal.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologyGraphFactProposal.tenant_id) == relationship.tenant_id)
    return list(session.scalars(stmt).all())


__all__ = [
    "RELATIONSHIP_FRESHNESS_FRESH",
    "RELATIONSHIP_FRESHNESS_STALE",
    "RELATIONSHIP_FRESHNESS_UNBACKED",
    "relationship_dataframe_row",
    "relationship_graph_edge_payload",
    "relationship_graph_metadata_lookup",
    "relationship_read_model",
    "relationship_read_models_for_entity",
]
