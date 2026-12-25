"""Cheap live-status endpoint for the ontology extraction console.

``GET /admin/ontology/status`` returns a ~1KB snapshot of everything the
console polls while an extraction is in flight: the project's current (or most
recent) extraction batch, document-entities execution queue health,
projection-run liveness, and the graph's entity/relationship counts. The job
bar's 3s poll and the console's 5s poll hit this endpoint; the heavy
``/admin/ontology/completeness`` payload is refetched only when one of these
signals moves.

The handler is deliberately ``def`` (not ``async def``): it opens a sync DB
session, so FastAPI runs it on the threadpool instead of blocking the event
loop. Query budget: 7 statements per request (project access + batch + queue
CTE + document-run liveness + tabular-run liveness + up to two indexed network
lookups), plus one aggregate when ``include_funnel=1`` asks for the project
extraction funnel; both budgets are
enforced by a statement-counter test in
``backend/tests/api/ontology/test_admin_ontology_live_status.py``.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.api.admin_ontology.completeness.queries import _project_tenant_filter
from backend.api.admin_ontology.completeness.schemas import (
    OntologyCompletenessQueueHealth,
)
from backend.api.admin_ontology.extraction_batches.schemas import ExtractionBatchRead
from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_access, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.network.projections.store import load_network_graph_projection
from backend.models.base import utcnow
from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_TERMINAL_STATUSES,
    OntologyExtractionBatch,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    MATERIALIZATION_RUN_STATUSES,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.document_execution_queue import (
    document_entity_execution_queue_health,
)

router = APIRouter(prefix="/admin/ontology", tags=["admin", "ontology"])


class OntologyLiveStatusRuns(BaseModel):
    """Projection-run liveness for the project (one grouped aggregate)."""

    running: int
    latest_started_at: Optional[datetime]
    latest_completed_at: Optional[datetime]


class OntologyLiveStatusGraph(BaseModel):
    """Last completed network build, including bundled relationships and resolution.

    Missing counts mean no completed build is available, not an empty ontology.
    These counts use the same world-type filters as the network workspace.
    """

    entities: int | None
    relationships: int | None


class OntologyLiveStatusTabularMaterializations(BaseModel):
    """Queued/running table projections, including expired worker leases."""

    queued: int
    running: int
    stalled: int
    latest_updated_at: Optional[datetime]


class OntologyProjectFunnel(BaseModel):
    """Project-level extraction funnel: the stamped funnel integers of each
    document's LATEST funnel-stamped run, summed (one aggregate statement)."""

    documents: int
    records_extracted: int
    records_parsed: int
    entities_bound: int
    entities_unbound: int
    relations_parsed: int
    edges_created: int


class OntologyLiveStatusResponse(BaseModel):
    """The console's poll payload. ``batch`` is the project's latest
    non-terminal extraction batch, falling back to the most recent one.
    ``funnel`` is populated only when the request asks for it."""

    project_id: uuid.UUID
    batch: Optional[ExtractionBatchRead]
    queue: OntologyCompletenessQueueHealth
    runs: OntologyLiveStatusRuns
    tabular_materializations: OntologyLiveStatusTabularMaterializations
    graph: OntologyLiveStatusGraph
    funnel: Optional[OntologyProjectFunnel] = None
    generated_at: datetime


def _current_batch(session: Session, *, project: Project) -> Optional[OntologyExtractionBatch]:
    """The latest non-terminal batch, else the most recent batch, in ONE query.

    Non-terminal rows sort first (boolean DESC), newest first within each
    group. Tenant scoping matches the batch list route: batches are stamped
    with the project's tenant at create time, so the filter is exact."""
    stmt = (
        select(OntologyExtractionBatch)
        .where(col(OntologyExtractionBatch.project_id) == project.id)
        .order_by(
            col(OntologyExtractionBatch.status).notin_(tuple(BATCH_TERMINAL_STATUSES)).desc(),
            col(OntologyExtractionBatch.created_at).desc(),
        )
        .limit(1)
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(OntologyExtractionBatch.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologyExtractionBatch.tenant_id) == project.tenant_id)
    return session.exec(stmt).first()


def _run_liveness(session: Session, *, project: Project) -> OntologyLiveStatusRuns:
    """Running count + latest started/completed timestamps in one aggregate.

    Tenant filtering is NULL-inclusive (``_project_tenant_filter``): legacy
    projection runs stamped ``project_id`` but left ``tenant_id`` NULL."""
    stmt = select(
        func.count(col(OntologyProjectionRun.id)).filter(
            # Projection runs use string statuses; "running" is the
            # model default and the only non-settled state.
            col(OntologyProjectionRun.status) == "running"
        ),
        func.max(col(OntologyProjectionRun.started_at)),
        func.max(col(OntologyProjectionRun.completed_at)),
    ).where(col(OntologyProjectionRun.project_id) == project.id)
    stmt = _project_tenant_filter(stmt, OntologyProjectionRun, project.tenant_id)
    running, latest_started_at, latest_completed_at = session.exec(stmt).one()
    return OntologyLiveStatusRuns(
        running=int(running or 0),
        latest_started_at=latest_started_at,
        latest_completed_at=latest_completed_at,
    )


def _graph_counts(session: Session, *, project: Project) -> OntologyLiveStatusGraph:
    """Read completed worker output without expanding source observations on each poll."""
    projection = load_network_graph_projection(
        session, project_id=project.id, tenant_id=project.tenant_id
    )
    return OntologyLiveStatusGraph(
        entities=projection.node_count if projection is not None else None,
        relationships=projection.edge_count if projection is not None else None,
    )


def _tabular_materialization_liveness(
    session: Session,
    *,
    project: Project,
) -> OntologyLiveStatusTabularMaterializations:
    """One aggregate that distinguishes active work from work that stopped moving.

    ``running`` counts every claimed run, ``stalled`` included: a stalled run
    still holds its lease and still has a worker, so dropping it out of the
    claimed count would make wedged work vanish from the panel that exists to
    show it.

    ``stalled`` counts two shapes, because they are two different failures and
    an operator needs both: a run the recovery sweep has flagged (alive, and
    no longer progressing) and a run whose lease has actually lapsed (nobody
    is renewing it, and the next sweep will reclaim it).
    """

    claimed = MATERIALIZATION_RUN_STATUSES.claimed
    stmt = select(
        func.count(col(TabularOntologyMaterializationRun.id)).filter(
            col(TabularOntologyMaterializationRun.status).in_(MATERIALIZATION_RUN_STATUSES.queued)
        ),
        func.count(col(TabularOntologyMaterializationRun.id)).filter(
            col(TabularOntologyMaterializationRun.status).in_(claimed)
        ),
        func.count(col(TabularOntologyMaterializationRun.id)).filter(
            (col(TabularOntologyMaterializationRun.status) == MATERIALIZATION_RUN_STATUSES.stalled)
            | (
                col(TabularOntologyMaterializationRun.status).in_(claimed)
                & (col(TabularOntologyMaterializationRun.lease_expires_at) < utcnow())
            )
        ),
        func.max(col(TabularOntologyMaterializationRun.updated_at)),
    ).where(col(TabularOntologyMaterializationRun.project_id) == project.id)
    stmt = _project_tenant_filter(
        stmt,
        TabularOntologyMaterializationRun,
        project.tenant_id,
    )
    queued, running, stalled, latest_updated_at = session.exec(stmt).one()
    return OntologyLiveStatusTabularMaterializations(
        queued=int(queued or 0),
        running=int(running or 0),
        stalled=int(stalled or 0),
        latest_updated_at=latest_updated_at,
    )


def _project_funnel(session: Session, *, project: Project) -> OntologyProjectFunnel:
    """Sum the stamped funnel integers of each document's latest stamped run.

    ``DISTINCT ON (source_asset_id)`` newest-first picks one run per document
    (re-extractions replace, never double-count); the outer aggregate sums the
    survivors. One statement, funnel-stamped rows only."""
    latest_stmt: Any = (
        sa_select(
            col(OntologyProjectionRun.records_extracted).label("records_extracted"),
            col(OntologyProjectionRun.records_parsed).label("records_parsed"),
            col(OntologyProjectionRun.entities_bound).label("entities_bound"),
            col(OntologyProjectionRun.entities_unbound).label("entities_unbound"),
            col(OntologyProjectionRun.relations_parsed).label("relations_parsed"),
            col(OntologyProjectionRun.edges_created).label("edges_created"),
        )
        .where(col(OntologyProjectionRun.project_id) == project.id)
        .where(col(OntologyProjectionRun.records_extracted).is_not(None))
        .distinct(col(OntologyProjectionRun.source_asset_id))
        .order_by(
            col(OntologyProjectionRun.source_asset_id),
            col(OntologyProjectionRun.started_at).desc(),
            col(OntologyProjectionRun.id).desc(),
        )
    )
    latest_stmt = _project_tenant_filter(latest_stmt, OntologyProjectionRun, project.tenant_id)
    latest = latest_stmt.subquery()
    sums = sa_select(
        func.count(),
        func.coalesce(func.sum(latest.c.records_extracted), 0),
        func.coalesce(func.sum(latest.c.records_parsed), 0),
        func.coalesce(func.sum(latest.c.entities_bound), 0),
        func.coalesce(func.sum(latest.c.entities_unbound), 0),
        func.coalesce(func.sum(latest.c.relations_parsed), 0),
        func.coalesce(func.sum(latest.c.edges_created), 0),
    ).select_from(latest)
    (
        documents,
        records_extracted,
        records_parsed,
        entities_bound,
        entities_unbound,
        relations_parsed,
        edges_created,
    ) = session.execute(sums).one()
    return OntologyProjectFunnel(
        documents=int(documents),
        records_extracted=int(records_extracted),
        records_parsed=int(records_parsed),
        entities_bound=int(entities_bound),
        entities_unbound=int(entities_unbound),
        relations_parsed=int(relations_parsed),
        edges_created=int(edges_created),
    )


def build_live_status(
    session: Session, *, project: Project, include_funnel: bool = False
) -> OntologyLiveStatusResponse:
    """Assemble the live-status payload: 5 statements (batch, queue CTE,
    run liveness, entity count, relationship count) plus one funnel aggregate
    when requested."""
    batch = _current_batch(session, project=project)
    queue = OntologyCompletenessQueueHealth(
        **document_entity_execution_queue_health(
            session, project_id=project.id, tenant_id=project.tenant_id
        )
    )
    runs = _run_liveness(session, project=project)
    tabular_materializations = _tabular_materialization_liveness(
        session,
        project=project,
    )
    graph = _graph_counts(session, project=project)
    funnel = _project_funnel(session, project=project) if include_funnel else None
    return OntologyLiveStatusResponse(
        project_id=project.id,
        batch=ExtractionBatchRead.from_batch(batch) if batch is not None else None,
        queue=queue,
        runs=runs,
        tabular_materializations=tabular_materializations,
        graph=graph,
        funnel=funnel,
        generated_at=datetime.now(timezone.utc),
    )


@router.get("/status", response_model=OntologyLiveStatusResponse)
def get_ontology_live_status(
    project_id: uuid.UUID = Query(...),
    include_funnel: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> OntologyLiveStatusResponse:
    """Cheap poll target for the extraction console (~1KB, 6 statements;
    ``include_funnel=1`` adds the one-statement project funnel aggregate)."""
    with get_session() as session:
        verify_project_capability(
            session, project_id, user, required_capability="ontology.build.read"
        )
        project = verify_project_access(session, project_id, user)
        return build_live_status(session, project=project, include_funnel=include_funnel)


__all__ = [
    "OntologyLiveStatusGraph",
    "OntologyLiveStatusResponse",
    "OntologyLiveStatusRuns",
    "OntologyLiveStatusTabularMaterializations",
    "OntologyProjectFunnel",
    "build_live_status",
    "router",
]
