"""Project run history, read from the existing execution ledgers."""

from __future__ import annotations

import base64
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, cast

import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.orm import load_only as sqlalchemy_load_only
from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import ProjectAuthz
from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    current_project_branch_id,
    exact_branch_scope_clause,
)
from backend.models.connectors.ingestion_jobs import CONNECTOR_SYNC_JOB_TYPE, IngestionJob
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.models.knowledge.ontology_extraction_batches import OntologyExtractionBatch
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.activity.connection_health import visible_connections
from backend.modules.activity.run_status import STATUS_GROUPS
from backend.modules.activity.service import visible_asset_reference
from backend.modules.app_workspaces.compiler import JOB_TYPE as APP_BUILD_JOB_TYPE

# SQLModel exposes mapped attributes as their value type to static checkers.
load_columns = cast(Any, sqlalchemy_load_only)


@dataclass(frozen=True)
class RunHealthItem:
    id: uuid.UUID
    kind: str
    label: str
    status: str
    created_at: datetime
    updated_at: datetime
    resource_id: uuid.UUID | None = None
    parent_run_id: uuid.UUID | None = None
    failed_items: int = 0


@dataclass(frozen=True)
class RunCursor:
    created_at: datetime
    kind: str
    id: uuid.UUID

    def encode(self) -> str:
        value = {"at": self.created_at.isoformat(), "kind": self.kind, "id": str(self.id)}
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode()

    @classmethod
    def decode(cls, value: str | None) -> RunCursor | None:
        if not value:
            return None
        try:
            data = json.loads(base64.urlsafe_b64decode(value.encode()))
            at = datetime.fromisoformat(data["at"])
            if at.tzinfo is None or data["kind"] not in RUN_KINDS:
                raise ValueError("invalid cursor")
            return cls(created_at=at, kind=data["kind"], id=uuid.UUID(data["id"]))
        except (ValueError, TypeError, KeyError, UnicodeError) as exc:
            raise HTTPException(400, "Invalid run cursor") from exc


RUN_KINDS = frozenset(
    {"pipeline", "legacy_pipeline", "sync", "ingestion", "extraction", "resolution", "projection"}
)


def _utc(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def _after_cursor(statement: Any, model: Any, kind: str, cursor: RunCursor | None) -> Any:
    if cursor is None:
        return statement
    timestamp = col(model.created_at)
    earlier = timestamp < cursor.created_at
    if kind < cursor.kind:
        earlier = sa.or_(earlier, timestamp == cursor.created_at)
    elif kind == cursor.kind:
        earlier = sa.or_(
            earlier, sa.and_(timestamp == cursor.created_at, col(model.id) < cursor.id)
        )
    return statement.where(earlier)


def _page_rows(
    session: Session, statement: Any, model: Any, kind: str, cursor: RunCursor | None, limit: int
) -> list[Any]:
    statement = _after_cursor(statement, model, kind, cursor)
    return list(
        session.exec(
            statement.order_by(col(model.created_at).desc(), col(model.id).desc()).limit(limit)
        ).all()
    )


def _tenant(statement: Any, model: Any, project: Project) -> Any:
    return statement.where(
        col(model.project_id) == project.id, col(model.tenant_id) == project.tenant_id
    )


def list_run_health(
    session: Session,
    project: Project,
    user: AuthUser,
    authz: ProjectAuthz,
    *,
    cursor: RunCursor | None,
    limit: int,
    kind_filter: str | None,
    status_filter: str | None,
    can_view_managed: bool,
) -> tuple[list[RunHealthItem], str | None]:
    """Merge keyset-paginated source ledgers without dropping older runs."""
    rows: list[RunHealthItem] = []
    needed = limit + 1
    visible = (
        visible_connections(session, project, user)
        if authz.can("connector.read") and (kind_filter is None or kind_filter == "sync")
        else []
    )
    connections = {row.id: row for row in visible}

    def wants(kind: str) -> bool:
        return kind_filter is None or kind_filter == kind

    def filter_status(statement: Any, model: Any, failed_column: Any = None) -> Any:
        if status_filter is None:
            return statement
        match: sa.ColumnElement[bool] = col(model.status).in_(STATUS_GROUPS[status_filter])
        if failed_column is not None:
            if status_filter == "attention":
                match = sa.or_(
                    match,
                    sa.and_(col(model.status).in_(STATUS_GROUPS["complete"]), failed_column > 0),
                )
            elif status_filter == "complete":
                match = sa.and_(match, failed_column == 0)
        return statement.where(match)

    def add(
        row: Any,
        kind: str,
        label: str,
        *,
        resource_id: uuid.UUID | None = None,
        parent: uuid.UUID | None = None,
        failed: int = 0,
    ) -> None:
        rows.append(
            RunHealthItem(
                id=row.id,
                kind=kind,
                label=label,
                status=row.status,
                created_at=_utc(row.created_at),
                updated_at=_utc(row.updated_at),
                resource_id=resource_id,
                parent_run_id=parent,
                failed_items=failed,
            )
        )

    if wants("pipeline") and authz.can("pipeline.read") and can_view_managed:
        stmt = _tenant(
            select(ManagedPipelineRun, ManagedPipelineDefinition.name).join(
                ManagedPipelineDefinition,
                col(ManagedPipelineDefinition.id) == col(ManagedPipelineRun.definition_id),
            ),
            ManagedPipelineRun,
            project,
        )
        stmt = stmt.options(
            load_columns(
                ManagedPipelineRun.id,
                ManagedPipelineRun.definition_id,
                ManagedPipelineRun.status,
                ManagedPipelineRun.created_at,
                ManagedPipelineRun.updated_at,
            )
        )
        stmt = stmt.where(exact_branch_scope_clause(ManagedPipelineRun)).where(
            col(ManagedPipelineDefinition.project_id) == project.id,
            col(ManagedPipelineDefinition.tenant_id) == project.tenant_id,
            branch_scope_clause(ManagedPipelineDefinition),
            visible_asset_reference(
                sa.literal("workflow_automation"), col(ManagedPipelineRun.definition_id)
            ),
        )
        stmt = filter_status(stmt, ManagedPipelineRun)
        for run, name in _page_rows(session, stmt, ManagedPipelineRun, "pipeline", cursor, needed):
            add(run, "pipeline", name, resource_id=run.definition_id)
    if authz.can("asset.read.metadata"):
        for kind in ("sync", "ingestion"):
            if not wants(kind):
                continue
            stmt = _tenant(select(IngestionJob), IngestionJob, project).where(
                exact_branch_scope_clause(IngestionJob)
            )
            stmt = stmt.options(
                load_columns(
                    IngestionJob.id,
                    IngestionJob.status,
                    IngestionJob.created_at,
                    IngestionJob.updated_at,
                    IngestionJob.job_type,
                    IngestionJob.connector_id,
                    IngestionJob.pipeline_run_id,
                    IngestionJob.failed_files,
                )
            )
            stmt = stmt.where(col(IngestionJob.job_type) != APP_BUILD_JOB_TYPE)
            stmt = stmt.where(
                sa.or_(
                    col(IngestionJob.job_type) != "file_promotion",
                    col(IngestionJob.started_by)
                    == (uuid.UUID(user.user_id) if user.principal_kind == "user" else None),
                )
            )
            stmt = stmt.where(
                col(IngestionJob.job_type) == CONNECTOR_SYNC_JOB_TYPE
                if kind == "sync"
                else col(IngestionJob.job_type) != CONNECTOR_SYNC_JOB_TYPE
            )
            if kind == "sync":
                stmt = stmt.where(
                    sa.or_(
                        col(IngestionJob.connector_id).is_(None),
                        col(IngestionJob.connector_id).in_(connections),
                    )
                )
            stmt = filter_status(stmt, IngestionJob, col(IngestionJob.failed_files))
            for run in _page_rows(session, stmt, IngestionJob, kind, cursor, needed):
                connector = connections.get(run.connector_id)
                label = (
                    connector.display_name
                    if connector and connector.display_name
                    else run.job_type.replace("_", " ").capitalize()
                )
                add(
                    run,
                    kind,
                    label,
                    resource_id=run.connector_id,
                    parent=run.pipeline_run_id,
                    failed=run.failed_files,
                )
    if wants("extraction") and authz.can("ontology.build.read"):
        stmt = _tenant(select(OntologyExtractionBatch), OntologyExtractionBatch, project).where(
            exact_branch_scope_clause(OntologyExtractionBatch)
        )
        stmt = stmt.options(
            load_columns(
                OntologyExtractionBatch.id,
                OntologyExtractionBatch.status,
                OntologyExtractionBatch.created_at,
                OntologyExtractionBatch.updated_at,
                OntologyExtractionBatch.failed,
            )
        )
        stmt = filter_status(stmt, OntologyExtractionBatch, col(OntologyExtractionBatch.failed))
        for run in _page_rows(session, stmt, OntologyExtractionBatch, "extraction", cursor, needed):
            add(run, "extraction", "Pull from files", failed=run.failed)
    if (
        wants("resolution")
        and authz.can("ontology.data.read")
        and authz.can("ontology.identity_resolution.read")
    ):
        stmt = _tenant(select(EntityResolutionRun), EntityResolutionRun, project).where(
            exact_branch_scope_clause(EntityResolutionRun)
        )
        stmt = stmt.options(
            load_columns(
                EntityResolutionRun.id,
                EntityResolutionRun.status,
                EntityResolutionRun.created_at,
                EntityResolutionRun.updated_at,
                EntityResolutionRun.entity_type_name,
                EntityResolutionRun.contract_id,
            )
        )
        stmt = stmt.where(
            sa.func.jsonb_extract_path_text(
                EntityResolutionRun.metadata_json, "resolution_cycle", "cycle_run_id"
            ).is_(None)
        )
        stmt = filter_status(stmt, EntityResolutionRun)
        for run in _page_rows(session, stmt, EntityResolutionRun, "resolution", cursor, needed):
            add(
                run, "resolution", f"{run.entity_type_name} duplicates", resource_id=run.contract_id
            )
    if wants("projection") and authz.can("ontology.build.read"):
        stmt = _tenant(select(OntologyProjectionRun), OntologyProjectionRun, project).where(
            exact_branch_scope_clause(OntologyProjectionRun)
        )
        stmt = stmt.options(
            load_columns(
                OntologyProjectionRun.id,
                OntologyProjectionRun.status,
                OntologyProjectionRun.created_at,
                OntologyProjectionRun.updated_at,
                OntologyProjectionRun.source_asset_id,
            )
        )
        stmt = stmt.where(
            visible_asset_reference(
                col(OntologyProjectionRun.source_asset_kind),
                col(OntologyProjectionRun.source_asset_id),
            )
        )
        stmt = filter_status(stmt, OntologyProjectionRun)
        for run in _page_rows(session, stmt, OntologyProjectionRun, "projection", cursor, needed):
            add(run, "projection", "Data Map processing", resource_id=run.source_asset_id)
    if (
        wants("legacy_pipeline")
        and authz.can("pipeline.read")
        and current_project_branch_id() is None
    ):
        stmt = _tenant(select(PipelineRun), PipelineRun, project).where(
            col(PipelineRun.job_id).is_(None)
        )
        stmt = stmt.options(
            load_columns(
                PipelineRun.id,
                PipelineRun.status,
                PipelineRun.created_at,
                PipelineRun.updated_at,
                PipelineRun.pipeline_type,
                PipelineRun.failed_items,
            )
        )
        stmt = filter_status(stmt, PipelineRun, col(PipelineRun.failed_items))
        for run in _page_rows(session, stmt, PipelineRun, "legacy_pipeline", cursor, needed):
            add(
                run,
                "legacy_pipeline",
                run.pipeline_type.replace("_", " ").capitalize(),
                failed=run.failed_items,
            )

    rows.sort(key=lambda item: (item.created_at, item.kind, item.id), reverse=True)
    page = rows[:limit]
    next_cursor = (
        RunCursor(page[-1].created_at, page[-1].kind, page[-1].id).encode()
        if len(rows) > limit
        else None
    )
    return page, next_cursor
