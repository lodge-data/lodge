"""Admin API for ontology projection policies."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import has_tenant_capability, require_tenant_capability
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ops.audit_log import record_event
from backend.models.documents.documents import Document
from backend.models.knowledge.ontology_projection_policies import (
    OntologyProjectionPolicy,
    OntologyProjectionPolicyCreate,
    OntologyProjectionPolicyEffectiveRead,
    OntologyProjectionPolicyList,
    OntologyProjectionPolicyRead,
    OntologyProjectionPolicyUpdate,
)
from backend.models.tables.data_tables import DataTable
from backend.modules.asset_graph.core.downstream_policy import DOWNSTREAM_POLICY_PIPELINE_DEFERRED
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.runner import (
    PROJECTION_POLICY_MODES,
    normalize_projection_policy_mode,
    normalize_projection_stage_order,
    resolve_projection_policy,
)

router = APIRouter(
    prefix="/admin/ontology/projection-policies",
    tags=["admin", "ontology"],
)


def _tenant_filter(stmt: Any, tenant_id: uuid.UUID | None) -> Any:
    if tenant_id is None:
        return stmt.where(col(OntologyProjectionPolicy.tenant_id).is_(None))
    return stmt.where(col(OntologyProjectionPolicy.tenant_id) == tenant_id)


def _row_or_404(
    session: Session,
    policy_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> OntologyProjectionPolicy:
    row = session.get(OntologyProjectionPolicy, policy_id)
    if row is None or (tenant_id is not None and row.tenant_id != tenant_id):
        raise HTTPException(status_code=404, detail="projection policy not found")
    return row


def _normalize_asset_kind(raw: str | None) -> str | None:
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    try:
        return AssetKind(value).value
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"source_asset_kind must be one of: {[kind.value for kind in AssetKind]}",
        ) from exc


def _normalize_target_key(raw: str | None) -> str:
    value = str(raw or "tabular_ontology").strip()
    if not value:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="target_asset_key must not be empty",
        )
    return value


def _normalize_mode_for_write(raw: str | None) -> str:
    value = str(raw or "").strip().lower()
    accepted = set(PROJECTION_POLICY_MODES) | {DOWNSTREAM_POLICY_PIPELINE_DEFERRED}
    if value not in accepted:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"mode must be one of: {sorted(accepted)}",
        )
    return normalize_projection_policy_mode(value)


def _normalize_string_list(raw: list[str] | None, *, field_name: str) -> list[str]:
    if raw is None:
        return []
    values: list[str] = []
    for item in raw:
        value = str(item).strip()
        if not value:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"{field_name} must not contain empty values",
            )
        if value not in values:
            values.append(value)
    return values


def _resolve_project_and_tenant(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    source_asset_kind: str | None,
    source_asset_id: uuid.UUID | None,
    tenant_id: uuid.UUID | None,
    user: AuthUser,
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    if source_asset_id is not None and source_asset_kind is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="source_asset_kind is required when source_asset_id is set",
        )

    resolved_project_id = project_id
    resolved_tenant_id = tenant_id
    if project_id is not None:
        project = verify_project_access(session, project_id, user, capability="ontology.build.read")
        resolved_tenant_id = project.tenant_id

    if source_asset_kind == AssetKind.DATATABLE.value and source_asset_id is not None:
        table = visible_scoped_row_or_none(session, DataTable, source_asset_id)
        if table is None:
            raise HTTPException(status_code=404, detail="source datatable not found")
        if resolved_project_id is not None and table.project_id != resolved_project_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="source datatable is outside the requested project",
            )
        if tenant_id is not None and table.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail="source datatable not found")
        resolved_project_id = table.project_id
        resolved_tenant_id = table.tenant_id

    if source_asset_kind == AssetKind.DOCUMENT.value and source_asset_id is not None:
        document = session.get(Document, source_asset_id)
        if document is None:
            raise HTTPException(status_code=404, detail="source document not found")
        if resolved_project_id is not None and document.project_id != resolved_project_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="source document is outside the requested project",
            )
        if tenant_id is not None and document.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail="source document not found")
        resolved_project_id = document.project_id
        resolved_tenant_id = document.tenant_id

    return resolved_project_id, resolved_tenant_id


def _to_read(row: OntologyProjectionPolicy) -> OntologyProjectionPolicyRead:
    return OntologyProjectionPolicyRead.model_validate(row)


def _apply_create(
    row: OntologyProjectionPolicy,
    body: OntologyProjectionPolicyCreate,
) -> None:
    row.target_asset_key = _normalize_target_key(body.target_asset_key)
    row.enabled = body.enabled
    row.mode = _normalize_mode_for_write(body.mode)
    row.checkpoint_asset_keys = _normalize_string_list(
        body.checkpoint_asset_keys,
        field_name="checkpoint_asset_keys",
    )
    row.stage_order = list(normalize_projection_stage_order(body.stage_order))
    row.metadata_json = dict(body.metadata_json or {})


def _apply_update(
    row: OntologyProjectionPolicy,
    body: OntologyProjectionPolicyUpdate,
) -> None:
    fields_set: set[str] = getattr(body, "model_fields_set", set())
    if "target_asset_key" in fields_set:
        row.target_asset_key = _normalize_target_key(body.target_asset_key)
    if "enabled" in fields_set and body.enabled is not None:
        row.enabled = body.enabled
    if "mode" in fields_set:
        row.mode = _normalize_mode_for_write(body.mode)
    if "checkpoint_asset_keys" in fields_set:
        row.checkpoint_asset_keys = _normalize_string_list(
            body.checkpoint_asset_keys,
            field_name="checkpoint_asset_keys",
        )
    if "stage_order" in fields_set:
        row.stage_order = list(normalize_projection_stage_order(body.stage_order or []))
    if "metadata_json" in fields_set:
        row.metadata_json = dict(body.metadata_json or {})


@router.get("", response_model=OntologyProjectionPolicyList)
def list_projection_policies(
    project_id: uuid.UUID | None = None,
    source_asset_kind: str | None = None,
    source_asset_id: uuid.UUID | None = None,
    source_asset_id_is_null: bool = Query(default=False),
    target_asset_key: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
) -> OntologyProjectionPolicyList:
    tenant_id = get_tenant_id()
    source_kind = _normalize_asset_kind(source_asset_kind)
    with get_session() as session:
        if project_id is not None:
            verify_project_capability(
                session, project_id, user, required_capability="ontology.build.read"
            )
            project = verify_project_access(session, project_id, user)
            tenant_id = project.tenant_id
        elif not has_tenant_capability(user, "tenant.ontology.manage"):
            raise HTTPException(status_code=403, detail="Tenant ontology access required")
        stmt = _tenant_filter(select(OntologyProjectionPolicy), tenant_id)
        count_stmt = _tenant_filter(
            select(func.count()).select_from(OntologyProjectionPolicy), tenant_id
        )
        if project_id is not None:
            stmt = stmt.where(col(OntologyProjectionPolicy.project_id) == project_id)
            count_stmt = count_stmt.where(col(OntologyProjectionPolicy.project_id) == project_id)
        if source_kind is not None:
            stmt = stmt.where(col(OntologyProjectionPolicy.source_asset_kind) == source_kind)
            count_stmt = count_stmt.where(
                col(OntologyProjectionPolicy.source_asset_kind) == source_kind
            )
        if source_asset_id_is_null:
            stmt = stmt.where(col(OntologyProjectionPolicy.source_asset_id).is_(None))
            count_stmt = count_stmt.where(col(OntologyProjectionPolicy.source_asset_id).is_(None))
        elif source_asset_id is not None:
            stmt = stmt.where(col(OntologyProjectionPolicy.source_asset_id) == source_asset_id)
            count_stmt = count_stmt.where(
                col(OntologyProjectionPolicy.source_asset_id) == source_asset_id
            )
        if target_asset_key is not None:
            target_key = _normalize_target_key(target_asset_key)
            stmt = stmt.where(col(OntologyProjectionPolicy.target_asset_key) == target_key)
            count_stmt = count_stmt.where(
                col(OntologyProjectionPolicy.target_asset_key) == target_key
            )
        stmt = stmt.order_by(
            col(OntologyProjectionPolicy.updated_at).desc(),
            col(OntologyProjectionPolicy.id).desc(),
        ).limit(limit)
        total = int(session.scalar(count_stmt) or 0)
        rows = list(session.scalars(stmt).all())
        return OntologyProjectionPolicyList(
            policies=[_to_read(row) for row in rows],
            total=total,
            truncated=len(rows) < total,
        )


@router.get("/effective", response_model=OntologyProjectionPolicyEffectiveRead)
def get_effective_projection_policy(
    source_asset_kind: str,
    source_asset_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    target_asset_key: str = "tabular_ontology",
    fallback_mode: str | None = None,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> OntologyProjectionPolicyEffectiveRead:
    tenant_id = get_tenant_id()
    source_kind = _normalize_asset_kind(source_asset_kind)
    if source_kind is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="source_asset_kind must not be empty",
        )
    with get_session() as session:
        resolved_project_id, resolved_tenant_id = _resolve_project_and_tenant(
            session,
            project_id=project_id,
            source_asset_kind=source_kind,
            source_asset_id=source_asset_id,
            tenant_id=tenant_id,
            user=user,
        )
        policy = resolve_projection_policy(
            session,
            tenant_id=resolved_tenant_id,
            project_id=resolved_project_id,
            source_asset_kind=AssetKind(source_kind),
            source_asset_id=source_asset_id,
            target_asset_key=_normalize_target_key(target_asset_key),
            fallback_mode=fallback_mode,
        )
        return OntologyProjectionPolicyEffectiveRead(
            policy_id=policy.policy_id,
            row_id=policy.row_id,
            project_id=resolved_project_id,
            source_asset_kind=source_kind,
            source_asset_id=source_asset_id,
            target_asset_key=policy.target_asset_key,
            mode=policy.mode,
            dispatches_on_event=policy.dispatches_on_event,
            checkpoint_asset_keys=list(policy.checkpoint_asset_keys),
            stage_order=list(policy.stage_order),
        )


@router.post(
    "",
    response_model=OntologyProjectionPolicyRead,
    status_code=status.HTTP_201_CREATED,
)
def create_projection_policy(
    body: OntologyProjectionPolicyCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> OntologyProjectionPolicyRead:
    tenant_id = get_tenant_id()
    source_kind = _normalize_asset_kind(body.source_asset_kind)
    actor_id = parse_actor(user)
    with get_session() as session:
        project_id, row_tenant_id = _resolve_project_and_tenant(
            session,
            project_id=body.project_id,
            source_asset_kind=source_kind,
            source_asset_id=body.source_asset_id,
            tenant_id=tenant_id,
            user=user,
        )
        row = OntologyProjectionPolicy(
            tenant_id=row_tenant_id,
            project_id=project_id,
            source_asset_kind=source_kind,
            source_asset_id=body.source_asset_id,
            created_by=actor_id,
            updated_by=actor_id,
        )
        _apply_create(row, body)
        session.add(row)
        try:
            session.flush()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="projection policy already exists for that scope",
            ) from exc
        record_event(
            session=session,
            event_type="admin.ontology_projection_policy.create",
            actor=user,
            outcome="success",
            target_type="ontology_projection_policy",
            target_id=str(row.id),
            details={
                "project_id": str(project_id) if project_id else None,
                "source_asset_kind": source_kind,
                "source_asset_id": str(body.source_asset_id) if body.source_asset_id else None,
                "target_asset_key": row.target_asset_key,
                "mode": row.mode,
                "enabled": row.enabled,
            },
        )
        session.commit()
        session.refresh(row)
        return _to_read(row)


@router.patch("/{policy_id}", response_model=OntologyProjectionPolicyRead)
def update_projection_policy(
    policy_id: uuid.UUID,
    body: OntologyProjectionPolicyUpdate,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> OntologyProjectionPolicyRead:
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    source_kind = _normalize_asset_kind(body.source_asset_kind)
    with get_session() as session:
        row = _row_or_404(session, policy_id, tenant_id)
        fields_set: set[str] = getattr(body, "model_fields_set", set())
        if {"project_id", "source_asset_kind", "source_asset_id"} & fields_set:
            project_id, row_tenant_id = _resolve_project_and_tenant(
                session,
                project_id=body.project_id if "project_id" in fields_set else row.project_id,
                source_asset_kind=source_kind
                if "source_asset_kind" in fields_set
                else row.source_asset_kind,
                source_asset_id=body.source_asset_id
                if "source_asset_id" in fields_set
                else row.source_asset_id,
                tenant_id=tenant_id,
                user=user,
            )
            row.project_id = project_id
            row.tenant_id = row_tenant_id
            row.source_asset_kind = (
                source_kind if "source_asset_kind" in fields_set else row.source_asset_kind
            )
            if "source_asset_id" in fields_set:
                row.source_asset_id = body.source_asset_id
        _apply_update(row, body)
        row.updated_by = actor_id
        session.add(row)
        try:
            session.flush()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="projection policy already exists for that scope",
            ) from exc
        record_event(
            session=session,
            event_type="admin.ontology_projection_policy.update",
            actor=user,
            outcome="success",
            target_type="ontology_projection_policy",
            target_id=str(row.id),
            details={
                "project_id": str(row.project_id) if row.project_id else None,
                "source_asset_kind": row.source_asset_kind,
                "source_asset_id": str(row.source_asset_id) if row.source_asset_id else None,
                "target_asset_key": row.target_asset_key,
                "mode": row.mode,
                "enabled": row.enabled,
            },
        )
        session.commit()
        session.refresh(row)
        return _to_read(row)
