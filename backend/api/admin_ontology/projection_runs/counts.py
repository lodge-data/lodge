"""Per-run count aggregation: stamped-or-live counts for projection runs."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.api.admin_ontology.projection_runs.contracts import ProjectionRunCountsRead
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_PROPOSAL_STATUSES,
    OntologyGraphFactProposal,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.modules.ontology.projection.evidence_counts import (
    relationship_evidence_counts_by_run,
)


def counts_for_rows(
    session: Session,
    rows: list[OntologyProjectionRun],
) -> dict[uuid.UUID, ProjectionRunCountsRead]:
    """Stamped counts for finished rows; live counts only while a run is running.

    A live count is one grouped aggregate per output table, sized by what the
    runs wrote (a single failed run can own hundreds of thousands of rows), so
    it is reserved for rows whose numbers are still changing. A finished run
    that never stamped reports its stamps as they are, zeros included; the
    detail route recomputes one run on demand.
    """

    out: dict[uuid.UUID, ProjectionRunCountsRead] = {}
    live_ids: list[uuid.UUID] = []
    for row in rows:
        if row.status == "running":
            live_ids.append(row.id)
        else:
            out[row.id] = stamped_counts(row)
    out.update(counts_by_run(session, live_ids))
    return out


def stamped_counts(row: OntologyProjectionRun) -> ProjectionRunCountsRead:
    proposals = {status: 0 for status in GRAPH_FACT_PROPOSAL_STATUSES}
    for key, value in (row.proposal_counts or {}).items():
        proposals[str(key)] = int(value)
    return ProjectionRunCountsRead(
        canonical_entities=int(row.entity_count or 0),
        canonical_relationships=int(row.relationship_count or 0),
        entity_contributions=int(row.entity_contribution_count or 0),
        relationship_contributions=int(row.relationship_contribution_count or 0),
        property_provenance=int(row.property_provenance_count or 0),
        entity_profiles=int(row.entity_profile_count or 0),
        proposals=proposals,
    )


def counts_by_run(
    session: Session,
    run_ids: list[uuid.UUID],
) -> dict[uuid.UUID, ProjectionRunCountsRead]:
    if not run_ids:
        return {}
    counts: dict[uuid.UUID, ProjectionRunCountsRead] = {
        run_id: ProjectionRunCountsRead(
            proposals={status: 0 for status in GRAPH_FACT_PROPOSAL_STATUSES}
        )
        for run_id in run_ids
    }
    apply_simple_count(session, run_ids, Entity.projection_run_id, "canonical_entities", counts)
    apply_simple_count(
        session,
        run_ids,
        EntityRelationship.projection_run_id,
        "canonical_relationships",
        counts,
    )
    for evidence_run_id, evidence_count in relationship_evidence_counts_by_run(
        session, run_ids
    ).items():
        if evidence_run_id in counts:
            counts[evidence_run_id].relationship_contributions = evidence_count
    apply_simple_count(
        session,
        run_ids,
        OntologyEntityContribution.projection_run_id,
        "entity_contributions",
        counts,
    )
    apply_simple_count(
        session,
        run_ids,
        OntologyPropertyProvenance.projection_run_id,
        "property_provenance",
        counts,
    )
    apply_simple_count(session, run_ids, EntityProfile.projection_run_id, "entity_profiles", counts)
    proposal_run_id_col = col(OntologyGraphFactProposal.projection_run_id)
    proposal_status_col = col(OntologyGraphFactProposal.status)
    proposal_stmt = (
        select(proposal_run_id_col, proposal_status_col, func.count())
        .where(proposal_run_id_col.in_(run_ids))
        .group_by(proposal_run_id_col, proposal_status_col)
    )
    for run_id, proposal_status, count in session.exec(proposal_stmt).all():
        if run_id is not None and run_id in counts:
            counts[run_id].proposals[str(proposal_status)] = int(count)
    return counts


def apply_simple_count(
    session: Session,
    run_ids: list[uuid.UUID],
    column: Any,
    field_name: str,
    counts: dict[uuid.UUID, ProjectionRunCountsRead],
) -> None:
    stmt = select(column, func.count()).where(col(column).in_(run_ids)).group_by(column)
    for run_id, count in session.exec(stmt).all():
        if run_id is not None and run_id in counts:
            setattr(counts[run_id], field_name, int(count))
