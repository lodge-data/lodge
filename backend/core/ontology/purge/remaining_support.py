"""What still supports the graph rows a purge is about to remove.

A purge names the evidence that stays, one condition per evidence table. A row
with any staying evidence survives, and a merged record survives while any
record folded into it does.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.purge.statements import id_in, tenant_filter, tenant_ids
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.identity_resolution.revisions.survivor_sources import (
    RemovedSource,
    survivors_left_without_sources,
    survivors_with_sources,
)


def all_but(model: Any, row_ids: list[uuid.UUID]) -> list[Any]:
    """The condition that every row but these stays."""
    return [~id_in(col(model.id), row_ids)] if row_ids else []


def entities_supported_elsewhere(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    entity_ids: set[uuid.UUID],
    documents: Iterable[Any] = (),
    rows: Iterable[Any] = (),
    contributions: Iterable[Any] = (),
) -> set[uuid.UUID]:
    """Of these entities, those with staying evidence of their own."""

    if not entity_ids:
        return set()
    return {
        entity_id
        for model, entity_column, staying in (
            (EntityDocumentContribution, EntityDocumentContribution.entity_id, documents),
            (EntityTabularContribution, EntityTabularContribution.entity_id, rows),
            (
                OntologyEntityContribution,
                OntologyEntityContribution.canonical_entity_id,
                contributions,
            ),
        )
        for entity_id in tenant_ids(
            session,
            select(entity_column).where(
                id_in(col(entity_column), entity_ids),
                col(entity_column).is_not(None),
                *staying,
            ),
            model,
            tenant_id,
        )
    }


def relationships_with_other_contributions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    relationship_ids: set[uuid.UUID],
    document_contribution_ids: list[uuid.UUID],
    tabular_contribution_ids: list[uuid.UUID],
    relationship_contribution_ids: list[uuid.UUID],
) -> set[uuid.UUID]:
    """Of these relationships, those with evidence outside the listed contributions."""

    if not relationship_ids:
        return set()
    supported = {
        relationship_id
        for model, leaving in (
            (EntityDocumentContribution, document_contribution_ids),
            (EntityTabularContribution, tabular_contribution_ids),
            (OntologyRelationshipContribution, relationship_contribution_ids),
        )
        for relationship_id in tenant_ids(
            session,
            select(model.relationship_id).where(
                id_in(col(model.relationship_id), relationship_ids),
                col(model.relationship_id).is_not(None),
                *all_but(model, leaving),
            ),
            model,
            tenant_id,
        )
    }
    asserted = (
        select(TabularRelationshipAssertion.relationship_id)
        .join(
            EntityTabularContribution,
            col(EntityTabularContribution.id)
            == TabularRelationshipAssertion.entity_tabular_contribution_id,
        )
        .where(id_in(col(TabularRelationshipAssertion.relationship_id), relationship_ids))
    )
    if tabular_contribution_ids:
        asserted = asserted.where(
            ~id_in(
                col(TabularRelationshipAssertion.entity_tabular_contribution_id),
                tabular_contribution_ids,
            )
        )
    supported.update(tenant_ids(session, asserted, EntityTabularContribution, tenant_id))
    return supported


@dataclass(frozen=True)
class UnsupportedEntities:
    """The entities a connector purge archives, by what they were made from."""

    document_sourced: list[uuid.UUID]
    table_sourced: list[uuid.UUID]


def entities_left_unsupported(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: set[uuid.UUID],
    supported: set[uuid.UUID],
    removed: RemovedSource,
) -> UnsupportedEntities:
    """Of the purged sources' entities, and the survivors they fold into, those to archive."""

    found = UnsupportedEntities([], [])
    if not entity_ids:
        return found
    leaving = {str(document_id) for document_id in removed.document_ids}
    survivors = set(
        survivors_left_without_sources(
            session, project_id=project_id, member_ids=entity_ids, removed=removed
        )
    )
    # Only (id, source_documents) decides. Hydrating full Entity rows for every
    # candidate was the second dominant cost of a large purge.
    decided = select(Entity.id, Entity.source_documents).where(
        col(Entity.project_id) == project_id,
        id_in(col(Entity.id), entity_ids | survivors),
    )
    unsupported = {
        entity_id: list(documents or [])
        for entity_id, documents in session.execute(tenant_filter(decided, Entity, tenant_id)).all()
        if entity_id not in supported and not set(documents or []) - leaving
    }
    kept = survivors_with_sources(
        session, project_id=project_id, entity_ids=unsupported, removed=removed
    )
    for entity_id, documents in unsupported.items():
        if entity_id not in kept:
            (found.document_sourced if documents else found.table_sourced).append(entity_id)
    return found


__all__ = [
    "UnsupportedEntities",
    "all_but",
    "entities_left_unsupported",
    "entities_supported_elsewhere",
    "relationships_with_other_contributions",
]
