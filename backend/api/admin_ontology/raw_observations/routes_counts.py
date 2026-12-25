"""Curation-counts route: the Graph Curation page's tab-count badges."""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from fastapi import Depends, Query
from sqlmodel import col

from backend.api.admin_ontology.completeness.queries import _project_tenant_filter
from backend.api.admin_ontology.raw_observations.base import router
from backend.api.admin_ontology.raw_observations.models import CurationCounts
from backend.api.admin_ontology.raw_observations.queries import (
    UNBOUND_TYPE_KINDS,
    _base_filters,
)
from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_access, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
)
from backend.models.knowledge.ontology_graph_fact_proposals import (
    OntologyGraphFactProposal,
)
from backend.models.knowledge.ontology_resolution_observations import (
    RESOLUTION_UNRESOLVED,
    OntologyRawObservation,
)
from backend.modules.ontology.extraction_review.queries import (
    count_pending_extraction_reviews,
)
from backend.modules.ontology.projection.contract import REVIEW_STATUS_PROPOSED
from backend.modules.ontology.resolution.decisions import decision_stats


@router.get("/curation-counts", response_model=CurationCounts)
def get_curation_counts(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> CurationCounts:
    """Pending fact proposals, pending duplicate decisions, unbound groups,
    and document extractions held for review."""

    with get_session() as session:
        verify_project_capability(
            session, project_id, user, required_capability="ontology.build.read"
        )
        project = verify_project_access(session, project_id, user)

        facts_stmt = (
            sa.select(sa.func.count())
            .select_from(OntologyGraphFactProposal)
            .where(
                col(OntologyGraphFactProposal.project_id) == project.id,
                col(OntologyGraphFactProposal.status) == REVIEW_STATUS_PROPOSED,
            )
        )
        facts_stmt = _project_tenant_filter(
            facts_stmt, OntologyGraphFactProposal, project.tenant_id
        )

        # The duplicates badge must match the review queue exactly, so it
        # reuses decision_stats (which excludes pairs whose entities are no
        # longer live) instead of counting rows directly.
        duplicates_pending = int(
            decision_stats(session, tenant_id=project.tenant_id, project_id=project.id)[
                "by_status"
            ].get(RESOLUTION_DECISION_PROPOSED, 0)
        )

        groups = (
            sa.select(
                col(OntologyRawObservation.observation_kind),
                col(OntologyRawObservation.normalized_name),
            )
            .where(
                col(OntologyRawObservation.resolution_status) == RESOLUTION_UNRESOLVED,
                col(OntologyRawObservation.observation_kind).in_(UNBOUND_TYPE_KINDS),
            )
            .group_by(
                col(OntologyRawObservation.observation_kind),
                col(OntologyRawObservation.normalized_name),
            )
        )
        groups = _base_filters(groups, project=project)
        unbound_stmt = sa.select(sa.func.count()).select_from(groups.subquery())

        return CurationCounts(
            facts_pending=int(session.execute(facts_stmt).scalar_one()),
            duplicates_pending=duplicates_pending,
            unbound_groups=int(session.execute(unbound_stmt).scalar_one()),
            extractions_pending=count_pending_extraction_reviews(
                session, tenant_id=project.tenant_id, project_id=project.id
            ),
        )
