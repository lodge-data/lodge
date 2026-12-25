"""Admin realtime health routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, status
from sqlmodel import select

from backend.api.admin_realtime.schemas import RealtimeHealthCheck, RealtimeHealthResponse
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.auth.tokens import create_token, decode_token
from backend.core.clients.redis import get_redis
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind

router = APIRouter()


def _health_check(
    name: str,
    ok: bool,
    detail: str | None = None,
    action: str | None = None,
) -> RealtimeHealthCheck:
    return RealtimeHealthCheck(name=name, ok=ok, detail=detail, action=action)


def _url_points_to_loopback(url: str) -> bool:
    hostname = (urlparse(url).hostname or "").lower()
    if hostname == "localhost":
        return True
    try:
        return ip_address(hostname).is_loopback
    except ValueError:
        return False


def _hocuspocus_unreachable_action() -> str:
    if _url_points_to_loopback(settings.realtime_hocuspocus_health_url):
        return (
            "Start the local realtime service with make dev-local-realtime, or set "
            "LODGE_REALTIME_HOCUSPOCUS_HEALTH_URL to the reachable Hocuspocus health endpoint."
        )
    return (
        "Check the deployed realtime service, ingress or proxy routing, and "
        "LODGE_REALTIME_HOCUSPOCUS_HEALTH_URL. The API must be able to reach the "
        "Hocuspocus health endpoint."
    )


def _check_realtime_token_issuance() -> RealtimeHealthCheck:
    project_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    collab_document_id = uuid.uuid4()
    hocuspocus_name = f"{project_id}:{AssetKind.DOCUMENT_WORKSPACE.value}:{asset_id}:body"

    try:
        token = create_token(
            {
                "typ": "realtime_collab",
                "scope": "hocuspocus",
                "sub": "realtime-health",
                "mode": "write",
                "project_id": str(project_id),
                "asset_kind": AssetKind.DOCUMENT_WORKSPACE.value,
                "asset_id": str(asset_id),
                "doc_key": "body",
                "hocuspocus_name": hocuspocus_name,
                "collab_document_id": str(collab_document_id),
            },
            timedelta(seconds=settings.realtime_session_ttl_seconds),
        )
        decoded = decode_token(token)
    except Exception:
        return _health_check(
            "token_issuance",
            False,
            "Realtime token minting failed.",
            "Check JWT signing configuration and realtime session TTL settings.",
        )

    if decoded is None:
        return _health_check(
            "token_issuance",
            False,
            "Realtime token could not be decoded.",
            (
                "Check JWT signing configuration; realtime clients cannot "
                "authenticate until this passes."
            ),
        )
    required_claims = {
        "typ": "realtime_collab",
        "scope": "hocuspocus",
        "hocuspocus_name": hocuspocus_name,
        "collab_document_id": str(collab_document_id),
    }
    for key, expected in required_claims.items():
        if decoded.get(key) != expected:
            return _health_check(
                "token_issuance",
                False,
                f"Realtime token claim {key} did not round-trip.",
                "Check realtime token claim generation before enabling collaborative editing.",
            )
    return _health_check("token_issuance", True)


def _check_realtime_redis() -> RealtimeHealthCheck:
    try:
        get_redis().ping()
    except Exception:
        return _health_check(
            "redis",
            False,
            "Redis ping failed.",
            "Start Redis or update the realtime Redis URL in the environment.",
        )
    return _health_check("redis", True)


def _check_hocuspocus_reachability() -> RealtimeHealthCheck:
    try:
        import httpx

        response = httpx.get(settings.realtime_hocuspocus_health_url, timeout=2.0)
    except Exception:
        return _health_check(
            "hocuspocus",
            False,
            "Hocuspocus health endpoint could not be reached.",
            _hocuspocus_unreachable_action(),
        )
    if response.status_code >= 400:
        return _health_check(
            "hocuspocus",
            False,
            f"Hocuspocus health endpoint returned HTTP {response.status_code}.",
            "Inspect the realtime service logs and health endpoint configuration.",
        )
    return _health_check("hocuspocus", True)


def _check_collab_persistence() -> RealtimeHealthCheck:
    probe_id = uuid.uuid4()
    try:
        with get_session() as session:
            # The database refuses collaboration state for an asset that does not
            # exist, so the rolled-back probe attaches to a real workspace.
            workspace = session.exec(
                select(DocumentWorkspace.project_id, DocumentWorkspace.id).limit(1)
            ).first()
            if workspace is None:
                session.scalars(select(CollabDocument.id).limit(1)).first()
                return _health_check(
                    "persistence",
                    True,
                    "Collab document table is reachable; no document workspace exists "
                    "for a write probe.",
                )
            project_id, asset_id = workspace
            hocuspocus_name = f"{project_id}:{AssetKind.DOCUMENT_WORKSPACE.value}:{asset_id}:health"
            transaction = session.begin_nested()
            try:
                session.add(
                    CollabDocument(
                        id=probe_id,
                        project_id=project_id,
                        asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                        asset_id=asset_id,
                        doc_key="health",
                        hocuspocus_name=hocuspocus_name,
                        materialized_text="health probe",
                    )
                )
                session.flush()
                stored = session.get(CollabDocument, probe_id)
                if stored is None:
                    return _health_check(
                        "persistence",
                        False,
                        "Collab document probe was not readable after write.",
                        "Check database migrations and collab_documents table permissions.",
                    )
            finally:
                transaction.rollback()
    except Exception:
        return _health_check(
            "persistence",
            False,
            "Collab document persistence probe failed.",
            "Check database connectivity and collab_documents schema state.",
        )
    return _health_check("persistence", True)


@router.get(
    "/health",
    response_model=RealtimeHealthResponse,
    status_code=status.HTTP_200_OK,
)
def realtime_health(
    _admin: AuthUser = Depends(
        require_tenant_capability("tenant.realtime.manage", read_tenant_records=True)
    ),
) -> RealtimeHealthResponse:
    """Run operator-facing realtime collaboration dependency checks."""
    checks = [
        _check_realtime_token_issuance(),
        _check_realtime_redis(),
        _check_hocuspocus_reachability(),
        _check_collab_persistence(),
    ]
    return RealtimeHealthResponse(
        ok=all(check.ok for check in checks),
        checked_at=datetime.now(timezone.utc),
        checks=checks,
    )
