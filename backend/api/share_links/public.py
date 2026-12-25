"""Public share-link redemption route."""

from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, Header, HTTPException, Request, status
from sqlmodel import Session

from backend.api.deps import get_session
from backend.api.share_links.payloads import build_share_payload
from backend.api.share_links.schemas import ShareLinkRedeemResponse
from backend.core.ops.audit_log import record_event
from backend.modules.share_links import (
    ShareRedeemError,
    ShareWrongPasswordError,
    redeem_share_link,
)

public_router = APIRouter(prefix="/share-links", tags=["share-links"])
logger = logging.getLogger(__name__)


@public_router.get("/{token}", response_model=ShareLinkRedeemResponse)
def redeem_share(
    request: Request,
    token: str,
    x_share_password: Optional[str] = Header(default=None, max_length=256),
) -> ShareLinkRedeemResponse:
    """Public, unauthenticated share-link redeem."""
    supplied_password = x_share_password
    client_ip = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    token_prefix = token[:13] + "..." if len(token) > 13 else token

    def _emit(
        session: Session,
        event_type: str,
        outcome: str,
        *,
        link_row: object | None = None,
        reason: str | None = None,
    ) -> None:
        details: dict[str, Any] = {"token_prefix": token_prefix}
        if reason is not None:
            details["reason"] = reason
        target_type: Optional[str] = None
        target_id: Optional[str] = None
        if link_row is not None:
            details["share_link_id"] = str(link_row.id)  # type: ignore[attr-defined]
            target_type = link_row.asset_kind  # type: ignore[attr-defined]
            target_id = str(link_row.asset_id)  # type: ignore[attr-defined]
        record_event(
            session=session,
            event_type=event_type,
            outcome=outcome,
            target_type=target_type,
            target_id=target_id,
            ip_address=client_ip,
            user_agent=user_agent,
            details=details,
        )

    with get_session() as session:
        try:
            row = redeem_share_link(session, plaintext=token, password=supplied_password)
        except ShareWrongPasswordError as exc:
            logger.info("share redeem rejected (password): %s", exc)
            session.commit()
            _emit(
                session,
                "share.link.redeem_failed",
                "failure",
                link_row=exc.link,
                reason="bad_password",
            )
            session.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="password required or wrong",
            ) from exc
        except ShareRedeemError as exc:
            logger.info("share redeem rejected: %s", exc)
            session.commit()
            _emit(session, "share.link.redeem_failed", "failure", reason=str(exc)[:64])
            session.commit()
            raise HTTPException(status_code=404, detail="share link not found") from exc
        try:
            payload = build_share_payload(session, row.asset_kind, row.asset_id)
        except Exception as exc:
            logger.exception("share redeem hydrate failed")
            session.commit()
            _emit(
                session,
                "share.link.redeem_failed",
                "failure",
                link_row=row,
                reason="hydrate_failed",
            )
            session.commit()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="share link payload unavailable",
            ) from exc
        session.commit()
        _emit(session, "share.link.redeemed", "success", link_row=row)
        session.commit()
        return ShareLinkRedeemResponse(
            asset_kind=row.asset_kind,
            asset_id=row.asset_id,
            expires_at=row.expires_at,
            **payload,
        )


__all__ = ["public_router", "redeem_share"]
