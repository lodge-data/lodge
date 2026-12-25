"""Shared helpers for admin ontology projection-run routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.api.admin_ontology.projection_runs.contracts import (
    ProjectionRunFilters,
    ProjectionRunGroupCountsRead,
    ProjectionRunPurgeScopeRequest,
)
from backend.api.deps import verify_project_access
from backend.core.auth.base import AuthUser
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.assets import AssetKind


def tenant_filter(stmt: Any, tenant_id: uuid.UUID | None) -> Any:
    if tenant_id is None:
        return stmt.where(col(OntologyProjectionRun.tenant_id).is_(None))
    return stmt.where(col(OntologyProjectionRun.tenant_id) == tenant_id)


def model_tenant_filter(stmt: Any, model: Any, tenant_id: uuid.UUID | None) -> Any:
    if tenant_id is None:
        return stmt.where(col(model.tenant_id).is_(None))
    return stmt.where(col(model.tenant_id) == tenant_id)


def normalize_asset_kind(raw: str | None) -> str | None:
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    try:
        return AssetKind(value).value
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"source_asset_kind must be one of: {[kind.value for kind in AssetKind]}",
        ) from exc


def apply_filters(
    stmt: Any,
    filters: ProjectionRunFilters,
) -> Any:
    stmt = tenant_filter(stmt, filters.tenant_id)
    if filters.run_id is not None:
        stmt = stmt.where(col(OntologyProjectionRun.id) == filters.run_id)
    if filters.project_id is not None:
        stmt = stmt.where(col(OntologyProjectionRun.project_id) == filters.project_id)
    if filters.status_filter:
        stmt = stmt.where(col(OntologyProjectionRun.status) == filters.status_filter)
    if filters.source_asset_kind:
        stmt = stmt.where(col(OntologyProjectionRun.source_asset_kind) == filters.source_asset_kind)
    if filters.source_asset_id is not None:
        stmt = stmt.where(col(OntologyProjectionRun.source_asset_id) == filters.source_asset_id)
    if filters.projector_id:
        stmt = stmt.where(col(OntologyProjectionRun.projector_id) == filters.projector_id)
    return stmt


def status_counts(
    session: Session,
    filters: ProjectionRunFilters,
) -> dict[str, int]:
    stmt = apply_filters(
        select(OntologyProjectionRun.status, func.count()).select_from(OntologyProjectionRun),
        filters,
    ).group_by(OntologyProjectionRun.status)
    return {str(status): int(count) for status, count in session.exec(stmt).all()}


def group_status(counts: ProjectionRunGroupCountsRead) -> str:
    if counts.failed:
        return "failed"
    if counts.blocked:
        return "blocked"
    if counts.running or counts.queued:
        return "running"
    if counts.unknown:
        return "unknown"
    return "completed"


def projection_run_or_404(
    session: Session,
    *,
    run_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    user: AuthUser,
) -> OntologyProjectionRun:
    row = session.get(OntologyProjectionRun, run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="projection run not found")
    if tenant_id is not None and row.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="projection run not found")
    project = verify_project_access(session, row.project_id, user, capability="ontology.build.read")
    if row.tenant_id != project.tenant_id:
        raise HTTPException(status_code=404, detail="projection run not found")
    return row


def resolve_purge_scope(
    run: OntologyProjectionRun,
    body: ProjectionRunPurgeScopeRequest | None,
) -> tuple[str, str]:
    requested_projector = (body.projector_id or "").strip() if body else ""
    requested_scope = (body.write_scope or "").strip() if body else ""
    if not requested_projector and not requested_scope:
        return run.projector_id, run.write_scope
    if not requested_projector or not requested_scope:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="projector_id and write_scope must be provided together",
        )
    allowed = purge_scopes_for_run(run)
    if (requested_projector, requested_scope) not in allowed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="selected purge scope is not recorded on this projection run",
        )
    return requested_projector, requested_scope


def purge_scopes_for_run(run: OntologyProjectionRun) -> set[tuple[str, str]]:
    scopes = {(run.projector_id, run.write_scope)}
    for raw in (run.stage_statuses or {}).values():
        if not isinstance(raw, dict):
            continue
        details = raw.get("details")
        if not isinstance(details, dict):
            continue
        projector_id = details.get("projector_id")
        write_scope = details.get("write_scope")
        if (
            isinstance(projector_id, str)
            and projector_id
            and isinstance(write_scope, str)
            and write_scope
        ):
            scopes.add((projector_id, write_scope))
    return scopes


def optional_uuid(value: Any) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def first_string(value: Any) -> str | None:
    if isinstance(value, list):
        for item in value:
            if isinstance(item, str) and item.strip():
                return item.strip()
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def string_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def elapsed_seconds(started_at: datetime | None, completed_at: datetime | None) -> float | None:
    if started_at is None or completed_at is None:
        return None
    return max((as_utc(completed_at) - as_utc(started_at)).total_seconds(), 0.0)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
