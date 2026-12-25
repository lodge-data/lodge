"""Admin endpoint for triggering the retention purge on demand."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

import backend.core.ops.retention as retention_ops
from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/retention", tags=["admin", "retention"])


class PurgeResponse(BaseModel):
    cutoff: str
    documents_purged: int
    chunks_purged: int
    retention_days: int


@router.post("/purge", response_model=PurgeResponse)
def purge_expired(
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> PurgeResponse:
    """Hard-delete soft-deleted documents older than the retention window."""
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    try:
        with get_session() as session:
            result = retention_ops.purge_expired_documents(session)
    except Exception as e:
        logger.exception("Retention purge failed")
        with get_session() as session:
            record_event(
                session=session,
                event_type="retention.purge",
                outcome="failure",
                actor=_admin,
                ip_address=ip,
                user_agent=ua,
                details={"error": str(e)},
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e),
        ) from e

    with get_session() as session:
        record_event(
            session=session,
            event_type="retention.purge",
            actor=_admin,
            ip_address=ip,
            user_agent=ua,
            details={
                "documents_purged": result.documents_purged,
                "chunks_purged": result.chunks_purged,
                "cutoff": result.cutoff.isoformat(),
            },
        )

    return PurgeResponse(
        cutoff=result.cutoff.isoformat(),
        documents_purged=result.documents_purged,
        chunks_purged=result.chunks_purged,
        retention_days=settings.retention_days,
    )
