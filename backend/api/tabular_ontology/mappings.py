"""Mapping, materialization, and run routes for tabular ontology."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_project_confined_tenant_capability
from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.api.tabular_ontology.common import (
    _latest_purge_run_payload,
    _mapping_or_404,
    _mapping_read,
    _tenant_filter,
)
from backend.api.tabular_ontology.models import MaterializeBody
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import branch_scope_clause, visible_scoped_row_or_none
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    MATERIALIZATION_RUN_STATUSES,
    TabularOntologyMapping,
    TabularOntologyMappingRead,
    TabularOntologyMaterializationRun,
    TabularOntologyMaterializationRunRead,
    TabularOntologyProjectMaterializationRunRead,
)
from backend.models.tables.tabular_ontology_purge import (
    TabularOntologyMappingPurgeRun,
    TabularOntologyMappingPurgeRunRead,
)
from backend.models.tables.tabular_ontology_schemas import TabularOntologyPropertyIndexRunRead
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.asset_graph.assets.tabular_ontology import TABULAR_ONTOLOGY_PARTITION_SPEC
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.ontology.projection.async_runs import (
    POST_COMMIT_MATERIALIZATION_DISPATCHES,
    enqueue_materialization_run,
    request_run_cancellation,
)
from backend.modules.ontology.projection.fair_queue import queue_positions
from backend.modules.ontology.projection.materialization_run_kind import (
    offer_materialization_run,
)
from backend.modules.ontology.projection.queue_estimates import estimated_wait_seconds
from backend.modules.ontology.tabular_mapping.property_index_recovery import (
    POST_COMMIT_PROPERTY_INDEX_DISPATCHES,
    dispatch_recovered_property_indexes,
)
from backend.modules.project_branches.scope_refusals import (
    cross_scope_write_detail,
    main_row_hidden_from_branch,
)

router = APIRouter()
logger = logging.getLogger(__name__)


def _dispatch_materialization_runs(
    pending_dispatches: set[tuple[uuid.UUID, uuid.UUID | None]],
) -> None:
    """Offer committed runs without turning a broker outage into a lost run."""

    for run_id, project_branch_id in pending_dispatches:
        offer_materialization_run(run_id=run_id, project_branch_id=project_branch_id)


@dataclass(frozen=True)
class _QueueStanding:
    """Where a queued run stands: its fair-queue position and estimated wait."""

    position: int | None = None
    estimated_wait_seconds: int | None = None


def _materialization_run_read(
    run: TabularOntologyMaterializationRun,
    index_run: TabularOntologyPropertyIndexRun | None = None,
    *,
    standing: _QueueStanding | None = None,
) -> TabularOntologyMaterializationRunRead:
    payload = TabularOntologyMaterializationRunRead.model_validate(run).model_dump()
    payload["property_index"] = (
        TabularOntologyPropertyIndexRunRead.model_validate(index_run) if index_run else None
    )
    standing = standing or _QueueStanding()
    payload["queue_position"] = standing.position
    payload["estimated_wait_seconds"] = standing.estimated_wait_seconds
    return TabularOntologyMaterializationRunRead.model_validate(payload)


def _queue_standings(
    session: Session, runs: Iterable[TabularOntologyMaterializationRun]
) -> dict[uuid.UUID, _QueueStanding]:
    """Positions and estimated waits for the queued runs among ``runs``.

    A cancel-requested run never waits for a turn, so it has neither.
    """

    queued = [
        run
        for run in runs
        if run.status in MATERIALIZATION_RUN_STATUSES.queued and run.cancel_requested_at is None
    ]
    if not queued:
        return {}
    positions = queue_positions(session, [run.id for run in queued])
    waits = estimated_wait_seconds(session, queued)
    return {
        run.id: _QueueStanding(
            position=positions.get(run.id), estimated_wait_seconds=waits.get(run.id)
        )
        for run in queued
    }


def _queue_standing(
    session: Session, run: TabularOntologyMaterializationRun
) -> _QueueStanding | None:
    return _queue_standings(session, [run]).get(run.id)


def _property_indexes_by_materialization(
    session: Session, run_ids: set[uuid.UUID]
) -> dict[uuid.UUID, TabularOntologyPropertyIndexRun]:
    if not run_ids:
        return {}
    rows = session.scalars(
        select(TabularOntologyPropertyIndexRun).where(
            col(TabularOntologyPropertyIndexRun.materialization_run_id).in_(run_ids),
            col(TabularOntologyPropertyIndexRun.is_current).is_(True),
        )
    ).all()
    return {row.materialization_run_id: row for row in rows}


@router.get(
    "/projects/{project_id}/ontology/tabular/materialization-runs",
    response_model=list[TabularOntologyProjectMaterializationRunRead],
)
def list_project_tabular_materialization_runs(
    project_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=100),
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> list[TabularOntologyProjectMaterializationRunRead]:
    """Recent branch-visible materializations for the Ontology Studio."""

    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="ontology.build.read")
        stmt = (
            select(
                TabularOntologyMaterializationRun,
                TabularOntologyMapping.name,
                DataTable.display_name,
            )
            .join(
                TabularOntologyMapping,
                col(TabularOntologyMapping.id) == col(TabularOntologyMaterializationRun.mapping_id),
            )
            .join(
                DataTable,
                col(DataTable.id) == col(TabularOntologyMaterializationRun.datatable_id),
            )
            .where(
                col(TabularOntologyMaterializationRun.project_id) == project.id,
                branch_scope_clause(TabularOntologyMaterializationRun),
                branch_scope_clause(TabularOntologyMapping),
                branch_scope_clause(DataTable),
            )
            .order_by(
                col(TabularOntologyMaterializationRun.started_at).desc(),
                col(TabularOntologyMaterializationRun.id).desc(),
            )
            .limit(limit)
        )
        stmt = _tenant_filter(
            stmt,
            TabularOntologyMaterializationRun,
            project.tenant_id,
        )
        rows = session.exec(stmt).all()
        indexes = _property_indexes_by_materialization(
            session, {run.id for run, _mapping_name, _datatable_name in rows}
        )
        standings = _queue_standings(session, [run for run, _mapping, _table in rows])
        return [
            TabularOntologyProjectMaterializationRunRead(
                **_materialization_run_read(
                    run, indexes.get(run.id), standing=standings.get(run.id)
                ).model_dump(),
                mapping_name=mapping_name,
                datatable_name=datatable_name,
            )
            for run, mapping_name, datatable_name in rows
        ]


@router.get(
    "/projects/{project_id}/ontology/tabular/mappings",
    response_model=list[TabularOntologyMappingRead],
)
def list_tabular_ontology_mappings(
    project_id: uuid.UUID,
    datatable_id: Optional[uuid.UUID] = None,
    include_archived: bool = False,
    # Read-only: gated below on the project-scoped `ontology.schema.read`
    # capability, not the tenant-admin `tenant.ontology.manage` capability
    # that governs mutating the mapping. Which entity type a table populates
    # is schema-level vocabulary every member role reads (the custom analyst,
    # reviewer and decision-authority roles hold ontology.schema.read but NOT
    # ontology.build.read, which covers projection runs and extraction
    # machinery). Gating this on ontology.build.read 404'd those members
    # ("Project not found") and the table page then claimed "No active
    # mapping" for a mapped table.
    user: AuthUser = Depends(get_current_user),
) -> list[TabularOntologyMappingRead]:
    with get_session() as session:
        project = verify_project_access(
            session, project_id, user, capability="ontology.schema.read"
        )
        stmt = select(TabularOntologyMapping).where(
            col(TabularOntologyMapping.project_id) == project_id,
            branch_scope_clause(TabularOntologyMapping),
        )
        stmt = _tenant_filter(stmt, TabularOntologyMapping, project.tenant_id)
        if datatable_id is not None:
            stmt = stmt.where(col(TabularOntologyMapping.datatable_id) == datatable_id)
        if not include_archived:
            stmt = stmt.where(col(TabularOntologyMapping.status) == "active")
        stmt = stmt.order_by(col(TabularOntologyMapping.updated_at).desc())
        rows = list(session.scalars(stmt).all())
        if not rows:
            return []
        table_ids = {row.datatable_id for row in rows}
        table_stmt = select(DataTable).where(
            col(DataTable.id).in_(table_ids),
            branch_scope_clause(DataTable),
        )
        table_stmt = table_stmt.where(col(DataTable.project_id) == project.id)
        table_stmt = _tenant_filter(table_stmt, DataTable, project.tenant_id)
        tables_by_id = {table.id: table for table in session.scalars(table_stmt).all()}
        latest_purge_by_mapping: dict[uuid.UUID, TabularOntologyMappingPurgeRun] = {}
        purge_stmt = (
            select(TabularOntologyMappingPurgeRun)
            .where(
                col(TabularOntologyMappingPurgeRun.mapping_id).in_({mapping.id for mapping in rows})
            )
            .order_by(
                col(TabularOntologyMappingPurgeRun.created_at).desc(),
                col(TabularOntologyMappingPurgeRun.id).desc(),
            )
        )
        purge_stmt = _tenant_filter(purge_stmt, TabularOntologyMappingPurgeRun, project.tenant_id)
        for purge_run in session.scalars(purge_stmt).all():
            latest_purge_by_mapping.setdefault(purge_run.mapping_id, purge_run)
        return [
            _mapping_read(
                session,
                mapping=row,
                datatable=tables_by_id[row.datatable_id],
                project=project,
                latest_purge_run=(
                    TabularOntologyMappingPurgeRunRead.model_validate(
                        latest_purge_by_mapping[row.id]
                    ).model_dump(mode="json")
                    if row.id in latest_purge_by_mapping
                    else None
                ),
            )
            for row in rows
            if row.datatable_id in tables_by_id
        ]


@router.get(
    "/ontology/tabular/mappings/{mapping_id}",
    response_model=TabularOntologyMappingRead,
)
def get_tabular_ontology_mapping(
    mapping_id: uuid.UUID,
    # Read-only, same reasoning as list_tabular_ontology_mappings above:
    # `_mapping_or_404` enforces the project-scoped `ontology.schema.read`
    # gate here, so the route does not also need the tenant-admin capability.
    user: AuthUser = Depends(get_current_user),
) -> TabularOntologyMappingRead:
    with get_session() as session:
        mapping, table, project = _mapping_or_404(
            session, mapping_id=mapping_id, user=user, capability="ontology.schema.read"
        )
        return _mapping_read(
            session,
            mapping=mapping,
            datatable=table,
            project=project,
            latest_purge_run=_latest_purge_run_payload(session, mapping=mapping, project=project),
        )


@router.post(
    "/ontology/tabular/mappings/{mapping_id}/materialize",
    response_model=TabularOntologyMaterializationRunRead,
)
def materialize_tabular_mapping(
    mapping_id: uuid.UUID,
    body: MaterializeBody,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyMaterializationRunRead:
    with get_session() as session:
        mapping, table, project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        if mapping.status != "active":
            raise HTTPException(status_code=409, detail="Only active mappings can be materialized")
        if body.allow_stale_schema:
            raise HTTPException(
                status_code=422,
                detail="Refresh and approve a current mapping before materialization.",
            )
        add_partition_key(session, TABULAR_ONTOLOGY_PARTITION_SPEC, str(mapping.id))
        # Queue, do not execute. Materializing a large table runs for
        # minutes; holding it open inside this request meant the proxy cut
        # the connection first, the operator watched a spinner on a dead
        # request, and navigating away abandoned the work with no way to
        # observe it. The client gets a run id immediately and polls
        # GET /ontology/tabular/materialization-runs/{run_id} for stage and
        # row progress.
        try:
            run = enqueue_materialization_run(
                session,
                mapping=mapping,
                datatable=table,
                tenant_id=project.tenant_id,
                actor_id=parse_actor(user),
                include_inferred_relationships=body.include_inferred_relationships,
                force_rebuild=body.force_rebuild,
                relationship_refresh=body.relationship_refresh,
            )
        except ValueError as exc:  # includes MaterializationRebuildConflict
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        pending_dispatches = session.info.pop(POST_COMMIT_MATERIALIZATION_DISPATCHES, set())
        pending_indexes = session.info.pop(POST_COMMIT_PROPERTY_INDEX_DISPATCHES, set())
        session.commit()
        session.refresh(run)
        index_run = _property_indexes_by_materialization(session, {run.id}).get(run.id)
        result = _materialization_run_read(run, index_run, standing=_queue_standing(session, run))
    # Enqueue AFTER the commit: a worker can pick the message up instantly,
    # and it must not race a row that is not visible yet.
    _dispatch_materialization_runs(pending_dispatches)
    dispatch_recovered_property_indexes(pending_indexes)
    return result


@router.get(
    "/ontology/tabular/materialization-runs/{run_id}",
    response_model=TabularOntologyMaterializationRunRead,
)
def get_tabular_materialization_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyMaterializationRunRead:
    with get_session() as session:
        run = visible_scoped_row_or_none(session, TabularOntologyMaterializationRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        verify_project_access(session, run.project_id, user, capability="ontology.build.read")
        index_run = next(
            iter(_property_indexes_by_materialization(session, {run.id}).values()), None
        )
        return _materialization_run_read(run, index_run, standing=_queue_standing(session, run))


@router.post(
    "/ontology/tabular/materialization-runs/{run_id}/cancel",
    response_model=TabularOntologyMaterializationRunRead,
)
def cancel_tabular_materialization_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyMaterializationRunRead:
    with get_session() as session:
        # A Main run is hidden from a branch; find it so the refusal can say why.
        run = visible_scoped_row_or_none(
            session, TabularOntologyMaterializationRun, run_id
        ) or main_row_hidden_from_branch(session, TabularOntologyMaterializationRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        verify_project_access(session, run.project_id, user, capability="ontology.build.read")
        refusal = cross_scope_write_detail(run, noun="materialization run", action="cancel it")
        if refusal is not None:
            raise HTTPException(status_code=409, detail=refusal)
        request_run_cancellation(session, run=run)
        index_run = session.exec(
            select(TabularOntologyPropertyIndexRun).where(
                col(TabularOntologyPropertyIndexRun.materialization_run_id) == run.id,
                col(TabularOntologyPropertyIndexRun.is_current).is_(True),
            )
        ).first()
        if index_run is not None:
            from backend.modules.ontology.tabular_mapping.property_index_runs import (
                request_property_index_cancellation,
            )

            request_property_index_cancellation(session, index_run)
        session.commit()
        session.refresh(run)
        return _materialization_run_read(run, index_run, standing=_queue_standing(session, run))


@router.get(
    "/ontology/tabular/mappings/{mapping_id}/runs",
    response_model=list[TabularOntologyMaterializationRunRead],
)
def list_tabular_mapping_runs(
    mapping_id: uuid.UUID,
    limit: int = Query(default=10, ge=1, le=100),
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> list[TabularOntologyMaterializationRunRead]:
    """Recent materialization runs for a mapping, newest first.

    Backs the inline-expansion view on /admin/pipelines: shows the
    operator the actual entity counts and timestamps that prove the
    connector -> table -> mapping -> entities pipeline is working.
    """
    with get_session() as session:
        mapping, _table, project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        stmt = (
            select(TabularOntologyMaterializationRun)
            .where(col(TabularOntologyMaterializationRun.mapping_id) == mapping.id)
            .order_by(col(TabularOntologyMaterializationRun.started_at).desc())
            .limit(limit)
        )
        stmt = _tenant_filter(stmt, TabularOntologyMaterializationRun, project.tenant_id)
        rows = session.scalars(stmt).all()
        indexes = _property_indexes_by_materialization(session, {run.id for run in rows})
        standings = _queue_standings(session, rows)
        return [
            _materialization_run_read(run, indexes.get(run.id), standing=standings.get(run.id))
            for run in rows
        ]
