"""Internal Hocuspocus realtime document routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from sqlmodel import select

from backend.api.deps import get_or_404, get_session
from backend.api.realtime.models import RealtimeAuditEventCreate
from backend.api.realtime.principal import realtime_principal_scope
from backend.api.realtime_materialization import _apply_materialized_update
from backend.core.auth.tokens import decode_token
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.communications.realtime_connections import RealtimeConnection
from backend.models.documents.collab_documents import CollabDocument, CollabDocumentStore
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.metering.write_gate import ensure_tenant_writable

router = APIRouter()


@router.post("/authenticate")
def authenticate_realtime_token(body: dict[str, str], request: Request) -> dict[str, Any]:
    token = body.get("token")
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing token")
    payload = _decode_realtime_collab_token(token)
    from backend.api.realtime.resources import metering_context

    return {
        **metering_context(request, payload),
        "ok": True,
        "user_id": payload["sub"],
        "mode": payload["mode"],
        "project_id": payload["project_id"],
        "asset_kind": payload["asset_kind"],
        "asset_id": payload["asset_id"],
        "doc_key": payload["doc_key"],
        "hocuspocus_name": payload["hocuspocus_name"],
        "collab_document_id": payload["collab_document_id"],
    }


def _decode_realtime_collab_token(token: str) -> dict[str, Any]:
    payload = decode_token(token)
    if (
        payload is None
        or payload.get("typ") != "realtime_collab"
        or payload.get("scope") != "hocuspocus"
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    return payload


def _decode_realtime_token_for_document(
    token: str,
    collab_document_id: uuid.UUID,
    *,
    require_write: bool = False,
) -> dict[str, Any]:
    payload = _decode_realtime_collab_token(token)
    if payload.get("collab_document_id") != str(collab_document_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token scope mismatch")
    if require_write and payload.get("mode") != "write":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Write token required")
    return payload


def _project_branch_scope(payload: dict[str, Any]) -> uuid.UUID | None:
    raw_branch_id = payload.get("project_branch_id")
    if raw_branch_id in (None, ""):
        return None
    try:
        return uuid.UUID(str(raw_branch_id))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
        ) from exc


def _ensure_realtime_token_matches_document(
    payload: dict[str, Any],
    collab: CollabDocument,
) -> None:
    token_branch_id = payload.get("project_branch_id")
    document_branch_id = (
        str(collab.project_branch_id) if collab.project_branch_id is not None else None
    )
    if token_branch_id != document_branch_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Token branch scope mismatch",
        )
    try:
        token_schema_version = int(payload.get("schema_version", 1))
    except (TypeError, ValueError):
        token_schema_version = 1
    if token_schema_version != collab.schema_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Realtime document state is stale; reopen the editor and retry",
        )


@router.post("/documents/{collab_document_id}/load")
def load_collab_document(
    collab_document_id: uuid.UUID,
    body: dict[str, str],
) -> dict[str, Any]:
    payload = _decode_realtime_token_for_document(body.get("token", ""), collab_document_id)
    with (
        selected_branch_scope(_project_branch_scope(payload)),
        get_session() as session,
        realtime_principal_scope(session, payload),
    ):
        collab = get_or_404(
            session,
            CollabDocument,
            collab_document_id,
            detail="Collab document not found",
        )
        _ensure_realtime_token_matches_document(payload, collab)
        return {
            "id": str(collab.id),
            "hocuspocus_name": collab.hocuspocus_name,
            "schema_version": collab.schema_version,
            "content_format": collab.content_format,
            "ydoc_state": collab.ydoc_state.hex() if collab.ydoc_state else None,
            "materialized_text": collab.materialized_text,
            "materialized_json": collab.materialized_json,
            "last_checkpoint_version_id": (
                str(collab.last_checkpoint_version_id)
                if collab.last_checkpoint_version_id
                else None
            ),
            "last_persisted_at": (
                collab.last_persisted_at.isoformat() if collab.last_persisted_at else None
            ),
        }


@router.post("/documents/{collab_document_id}/audit")
def audit_realtime_document_event(
    collab_document_id: uuid.UUID,
    body: RealtimeAuditEventCreate,
) -> dict[str, str]:
    payload = _decode_realtime_token_for_document(
        body.token,
        collab_document_id,
        require_write=body.verb == "realtime.document.store_failed",
    )
    project_branch_id = _project_branch_scope(payload)
    with (
        get_session() as session,
        selected_branch_scope(project_branch_id),
        realtime_principal_scope(session, payload),
    ):
        with selected_branch_scope(None):
            return _audit_document_event(
                session, collab_document_id, body, payload, project_branch_id
            )


def _audit_document_event(
    session,
    collab_document_id: uuid.UUID,
    body: RealtimeAuditEventCreate,
    payload: dict[str, Any],
    project_branch_id: uuid.UUID | None,
) -> dict[str, str]:
    with selected_branch_scope(project_branch_id):
        collab = get_or_404(
            session,
            CollabDocument,
            collab_document_id,
            detail="Collab document not found",
        )
        _ensure_realtime_token_matches_document(payload, collab)
    try:
        actor_id = uuid.UUID(payload["sub"])
    except (KeyError, ValueError, TypeError):
        actor_id = None
    event_payload: dict[str, Any] = {"doc_key": collab.doc_key}
    if body.socket_id:
        event_payload["socket_id"] = body.socket_id
    if body.clients_count is not None:
        event_payload["clients_count"] = body.clients_count
    if body.error_message:
        event_payload["error_message"] = body.error_message
    now = datetime.now(timezone.utc)
    if body.socket_id and body.verb == "realtime.connection.join":
        connection = session.scalars(
            select(RealtimeConnection).where(RealtimeConnection.socket_id == body.socket_id)
        ).one_or_none()
        if connection is None:
            connection = RealtimeConnection(
                socket_id=body.socket_id,
                collab_document_id=collab.id,
                project_id=collab.project_id,
                tenant_id=collab.tenant_id,
                asset_kind=collab.asset_kind,
                asset_id=collab.asset_id,
                doc_key=collab.doc_key,
                user_id=actor_id,
                connected_at=now,
                last_seen_at=now,
            )
        else:
            connection.collab_document_id = collab.id
            connection.project_id = collab.project_id
            connection.tenant_id = collab.tenant_id
            connection.asset_kind = collab.asset_kind
            connection.asset_id = collab.asset_id
            connection.doc_key = collab.doc_key
            connection.user_id = actor_id
            connection.last_seen_at = now
            connection.disconnected_at = None
            connection.disconnect_reason = None
        session.add(connection)
    elif body.socket_id and body.verb == "realtime.connection.disconnect":
        connection = session.scalars(
            select(RealtimeConnection).where(RealtimeConnection.socket_id == body.socket_id)
        ).one_or_none()
        if connection is not None and connection.disconnected_at is None:
            connection.last_seen_at = now
            connection.disconnected_at = now
            connection.disconnect_reason = "disconnect"
            session.add(connection)
    # Connection rows are branch-independent operational state, while the
    # durable event records where the collaboration happened. Flush the
    # control-plane row on Main before entering the signed branch scope for
    # the branch-owned event.
    session.flush()
    with selected_branch_scope(project_branch_id):
        publish_and_persist(
            session,
            build_domain_event(
                verb=body.verb,
                asset_kind=collab.asset_kind,
                asset_id=collab.asset_id,
                project_id=collab.project_id,
                tenant_id=collab.tenant_id,
                actor_id=actor_id,
                payload=event_payload,
            ),
        )
    session.commit()
    return {"status": "ok"}


@router.post("/documents/{collab_document_id}/store")
def store_collab_document(
    collab_document_id: uuid.UUID,
    body: CollabDocumentStore,
) -> dict[str, str]:
    payload = _decode_realtime_token_for_document(
        body.token,
        collab_document_id,
        require_write=True,
    )
    with (
        selected_branch_scope(_project_branch_scope(payload)),
        get_session() as session,
        realtime_principal_scope(session, payload),
    ):
        collab = get_or_404(
            session,
            CollabDocument,
            collab_document_id,
            detail="Collab document not found",
        )
        _ensure_realtime_token_matches_document(payload, collab)
        # A write token issued before the tenant became read-only must not
        # keep persisting edits.
        ensure_tenant_writable(session, collab.tenant_id)
        if body.ydoc_state_hex is not None:
            try:
                collab.ydoc_state = bytes.fromhex(body.ydoc_state_hex)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="ydoc_state_hex must be valid hexadecimal",
                ) from exc
        collab.last_persisted_at = datetime.now(timezone.utc)
        try:
            collab.updated_by = uuid.UUID(payload["sub"])
        except (KeyError, ValueError, TypeError):
            collab.updated_by = None
        session.add(collab)

        _apply_materialized_update(
            session,
            collab,
            materialized_text=body.materialized_text,
            materialized_json=body.materialized_json,
        )

        publish_and_persist(
            session,
            build_domain_event(
                verb="realtime.document.store",
                asset_kind=collab.asset_kind,
                asset_id=collab.asset_id,
                project_id=collab.project_id,
                actor_id=collab.updated_by,
                payload={"doc_key": collab.doc_key},
            ),
        )
        session.commit()
        return {"status": "ok"}
