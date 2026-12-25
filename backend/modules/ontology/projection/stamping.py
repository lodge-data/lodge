"""Denormalized count stamping for ontology projection runs.

``stamp_projection_run_counts`` runs the seven grouped output-count queries
scoped to ONE run id and writes the results onto the run row. It is called
from ``complete_projection_run`` (every run stamps its counts once, at
completion), from reconciliation when it closes a dead run, and re-called at
the end of the output-purge path so stamped counts never advertise purged
outputs. NULL columns mean "not stamped": the runs list then reports zeros
flagged ``counts_stamped=false``, and only a running run is counted live.

``stamp_projection_run_funnel`` copies the extraction-funnel integers from a
run's funnel dict onto the dedicated columns so lists and project aggregates
never need the metadata JSONB.
"""

from __future__ import annotations

from typing import Any, Mapping

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.modules.ontology.projection.evidence_counts import (
    relationship_evidence_counts_by_run,
)

# (model column, run attribute) pairs for the six simple output counts.
_COUNT_SOURCES: tuple[tuple[Any, str], ...] = (
    (Entity.projection_run_id, "entity_count"),
    (EntityRelationship.projection_run_id, "relationship_count"),
    (OntologyEntityContribution.projection_run_id, "entity_contribution_count"),
    (OntologyPropertyProvenance.projection_run_id, "property_provenance_count"),
    (EntityProfile.projection_run_id, "entity_profile_count"),
)

# Funnel integers persisted as dedicated columns (subset of the funnel dict).
FUNNEL_STAMP_FIELDS: tuple[str, ...] = (
    "records_extracted",
    "records_parsed",
    "entities_bound",
    "entities_unbound",
    "relations_parsed",
    "edges_created",
)


def stamp_projection_run_counts(session: Session, run: OntologyProjectionRun) -> None:
    """Stamp the run's output counts from seven single-run count queries."""

    for column, attribute in _COUNT_SOURCES:
        count = session.scalar(select(func.count()).where(col(column) == run.id))
        setattr(run, attribute, int(count or 0))
    run.relationship_contribution_count = relationship_evidence_counts_by_run(
        session, [run.id]
    ).get(run.id, 0)
    proposal_stmt = (
        select(col(OntologyGraphFactProposal.status), func.count())
        .where(col(OntologyGraphFactProposal.projection_run_id) == run.id)
        .group_by(col(OntologyGraphFactProposal.status))
    )
    run.proposal_counts = {
        str(status): int(count) for status, count in session.execute(proposal_stmt).all()
    }
    session.add(run)


def stamp_projection_run_funnel(
    run: OntologyProjectionRun,
    funnel: Mapping[str, Any],
) -> None:
    """Copy the funnel integers from ``funnel`` onto the run's columns."""

    for field in FUNNEL_STAMP_FIELDS:
        value = funnel.get(field)
        if value is not None:
            setattr(run, field, int(value))


__all__ = [
    "FUNNEL_STAMP_FIELDS",
    "stamp_projection_run_counts",
    "stamp_projection_run_funnel",
]
