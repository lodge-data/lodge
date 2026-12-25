"""Dependent-row repointing helpers for ontology registry merges."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import update
from sqlmodel import Session, col, select


def repoint_relationship_dependents(
    session: Session,
    *,
    from_relationship_id: uuid.UUID,
    to_relationship_id: uuid.UUID,
) -> None:
    """Move evidence/review rows before a duplicate relationship is deleted."""

    if from_relationship_id == to_relationship_id:
        return

    from backend.core.ontology.provenance.properties import (
        repoint_relationship_property_provenance,
    )
    from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
    from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
    from backend.models.knowledge.ontology_relationship_contributions import (
        OntologyRelationshipContribution,
    )
    from backend.models.knowledge.tabular_relationship_assertions import (
        TabularRelationshipAssertion,
    )
    from backend.models.tables.tabular_ontology import EntityTabularContribution

    repoint_relationship_property_provenance(
        session,
        from_relationship_id=from_relationship_id,
        to_relationship_id=to_relationship_id,
    )
    session.execute(
        update(TabularRelationshipAssertion)
        .where(col(TabularRelationshipAssertion.relationship_id) == from_relationship_id)
        .values(relationship_id=to_relationship_id)
        .execution_options(synchronize_session=False)
    )
    for model in (
        OntologyRelationshipContribution,
        OntologyGraphFactProposal,
        EntityDocumentContribution,
        EntityTabularContribution,
    ):
        rows = list(
            session.scalars(
                select(model).where(col(model.relationship_id) == from_relationship_id)
            ).all()
        )
        for row in rows:
            row.relationship_id = to_relationship_id
            row.updated_at = datetime.now(timezone.utc)
            session.add(row)
    session.flush()
