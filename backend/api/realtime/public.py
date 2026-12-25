"""Public realtime session and checkpoint routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_irb_active,
)
from backend.api.realtime.access import (
    _checkpoint_snapshot,
    _hocuspocus_name,
    _reject_source_body_write,
    _verify_asset_access,
)
from backend.api.realtime.origin import RealtimeOriginError, browser_realtime_url
from backend.api.realtime_materialization import _apply_materialized_update
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.auth.tokens import create_token
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    exact_branch_scope_clause,
)
from backend.models.assets.versions import AssetVersionRead
from backend.models.documents.collab_documents import (
    CollabDocument,
    RealtimeCheckpointCreate,
    RealtimeSessionCreate,
    RealtimeSessionRead,
)
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.metering.write_gate import ensure_tenant_writable
from backend.modules.realtime.collab_fence import initial_materialization
from backend.modules.versions import create_version

router = APIRouter()


@router.post("/sessions", response_model=RealtimeSessionRead)
def create_realtime_session(
    body: RealtimeSessionCreate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> RealtimeSessionRead:
    _reject_source_body_write(body)
    try:
        ws_url = browser_realtime_url(request)
    except RealtimeOriginError as exc:
        raise HTTPException(
            status_code=500,
            detail="Realtime public origin is misconfigured",
        ) from exc
    required_capability = "asset.read.metadata" if body.mode == "read" else "asset.write.content"
    with get_session() as session:
        project_id, asset = _verify_asset_access(
            session,
            asset_kind=body.asset_kind,
            asset_id=body.asset_id,
            user=user,
            required_capability=required_capability,
        )
        if body.mode == "write":
            ensure_tenant_writable(session, get_project_tenant_id(session, project_id))
            verify_project_irb_active(
                session,
                project_id,
                operation=ProjectPolicyOperation.REALTIME_WRITE,
            )
        hocuspocus_name = _hocuspocus_name(
            project_id,
            body.asset_kind,
            body.asset_id,
            body.doc_key,
            current_project_branch_id(),
        )
        collab = session.scalars(
            select(CollabDocument)
            .where(CollabDocument.project_id == project_id)
            .where(CollabDocument.asset_kind == body.asset_kind.value)
            .where(CollabDocument.asset_id == body.asset_id)
            .where(CollabDocument.doc_key == body.doc_key)
            .where(exact_branch_scope_clause(CollabDocument))
        ).one_or_none()
        if collab is None:
            materialized_text, materialized_json = initial_materialization(
                body.asset_kind,
                asset,
            )
            collab = CollabDocument(
                project_id=project_id,
                tenant_id=get_project_tenant_id(session, project_id),
                asset_kind=body.asset_kind.value,
                asset_id=body.asset_id,
                doc_key=body.doc_key,
                hocuspocus_name=hocuspocus_name,
                content_format="yjs",
                materialized_text=materialized_text,
                materialized_json=materialized_json,
                updated_by=parse_actor(user),
                project_branch_id=current_project_branch_id(),
            )
            session.add(collab)
            try:
                session.flush()
            except IntegrityError:
                session.rollback()
                collab = session.scalars(
                    select(CollabDocument)
                    .where(CollabDocument.project_id == project_id)
                    .where(CollabDocument.asset_kind == body.asset_kind.value)
                    .where(CollabDocument.asset_id == body.asset_id)
                    .where(CollabDocument.doc_key == body.doc_key)
                    .where(exact_branch_scope_clause(CollabDocument))
                ).one_or_none()
                if collab is None:
                    raise

        expires_at = datetime.now(timezone.utc) + timedelta(
            seconds=settings.realtime_session_ttl_seconds
        )
        token = create_token(
            {
                "typ": "realtime_collab",
                "scope": "hocuspocus",
                "sub": user.user_id,
                "mode": body.mode,
                "project_id": str(project_id),
                "asset_kind": body.asset_kind.value,
                "asset_id": str(body.asset_id),
                "doc_key": body.doc_key,
                "hocuspocus_name": hocuspocus_name,
                "collab_document_id": str(collab.id),
                "schema_version": collab.schema_version,
                "project_branch_id": (
                    str(collab.project_branch_id) if collab.project_branch_id else None
                ),
            },
            timedelta(seconds=settings.realtime_session_ttl_seconds),
        )
        publish_and_persist(
            session,
            build_domain_event(
                verb="realtime.session.create",
                asset_kind=body.asset_kind.value,
                asset_id=body.asset_id,
                project_id=project_id,
                actor_id=parse_actor(user),
                payload={"doc_key": body.doc_key, "mode": body.mode},
            ),
        )
        session.commit()
        return RealtimeSessionRead(
            ws_url=ws_url,
            hocuspocus_name=hocuspocus_name,
            token=token,
            expires_at=expires_at,
            collab_document_id=collab.id,
            mode=body.mode,
        )


@router.post("/documents/{collab_document_id}/checkpoint", response_model=AssetVersionRead)
def checkpoint_collab_document(
    collab_document_id: uuid.UUID,
    body: RealtimeCheckpointCreate | None = None,
    label: str | None = Query(default=None, max_length=256),
    user: AuthUser = Depends(get_current_user),
) -> AssetVersionRead:
    with get_session() as session:
        collab = session.exec(
            select(CollabDocument).where(
                CollabDocument.id == collab_document_id,
                exact_branch_scope_clause(CollabDocument),
            )
        ).one_or_none()
        if collab is None:
            raise HTTPException(status_code=404, detail="Asset not found")
        asset_kind = AssetKind(collab.asset_kind)
        project_id, _ = _verify_asset_access(
            session,
            asset_kind=asset_kind,
            asset_id=collab.asset_id,
            user=user,
            required_capability="asset.write.content",
        )
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.REALTIME_WRITE,
        )
        if body is not None:
            _apply_materialized_update(
                session,
                collab,
                materialized_text=body.materialized_text,
                materialized_json=body.materialized_json,
            )
            collab.last_persisted_at = datetime.now(timezone.utc)
            collab.updated_by = parse_actor(user)
        snapshot = _checkpoint_snapshot(session, collab)
        actor_id = parse_actor(user)
        version = create_version(
            session,
            asset_kind,
            collab.asset_id,
            snapshot,
            label=label,
            actor_id=actor_id,
            tenant_id=collab.tenant_id,
        )
        collab.last_checkpoint_version_id = version.id
        session.add(collab)
        publish_and_persist(
            session,
            build_domain_event(
                verb="realtime.document.checkpoint",
                asset_kind=collab.asset_kind,
                asset_id=collab.asset_id,
                project_id=collab.project_id,
                actor_id=actor_id,
                payload={
                    "doc_key": collab.doc_key,
                    "version_id": str(version.id),
                    "version_number": version.version_number,
                },
            ),
        )
        session.commit()
        session.refresh(version)
        return AssetVersionRead.model_validate(version)
