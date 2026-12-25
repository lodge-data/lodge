"""Admin CRUD for alert channels.

``/api/admin/alert-channels`` — list / create / patch / delete.
No endpoint ever returns the decrypted auth token; operators
rotate tokens by PATCH with a new ``auth_token`` string (passing
``null`` clears the token).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlmodel import Session, col

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.communications.alert_channels import (
    SEVERITY_CRITICAL,
    AlertChannel,
    AlertChannelCreate,
    AlertChannelRead,
    AlertChannelUpdate,
    AlertDelivery,
    AlertDeliveryRead,
)
from backend.modules.alerting import (
    UNSET,
    AlertChannelError,
    build_payload,
    create_channel,
    decrypt_token,
    delete_channel,
    list_channels,
    update_channel,
)
from backend.modules.alerting.http_poster import default_poster

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/alert-channels", tags=["admin", "alert-channels"])


class AlertChannelListResponse(BaseModel):
    channels: list[AlertChannelRead]


class AlertChannelTestResponse(BaseModel):
    delivery: AlertDeliveryRead


def _to_read(
    row: AlertChannel,
    *,
    last_delivery: AlertDelivery | None = None,
) -> AlertChannelRead:
    out = AlertChannelRead.model_validate(row)
    out.has_auth_token = row.auth_token_encrypted is not None
    out.last_delivery = (
        AlertDeliveryRead.model_validate(last_delivery) if last_delivery is not None else None
    )
    return out


def _last_deliveries(
    session: Session,
    channels: list[AlertChannel],
) -> dict[uuid.UUID, AlertDelivery]:
    channel_ids = [channel.id for channel in channels]
    if not channel_ids:
        return {}
    stmt = (
        select(AlertDelivery)
        .where(AlertDelivery.channel_id.in_(channel_ids))  # type: ignore[attr-defined]
        .order_by(AlertDelivery.created_at.desc())  # type: ignore[attr-defined]
    )
    by_channel: dict[uuid.UUID, AlertDelivery] = {}
    for delivery in session.execute(stmt).scalars():
        by_channel.setdefault(delivery.channel_id, delivery)
    return by_channel


def _send_test_delivery(row: AlertChannel) -> AlertDelivery:
    if not row.enabled:
        raise AlertChannelError("Enable this channel before sending a test alert")
    now = datetime.now(timezone.utc)
    fingerprint = f"admin-test:{row.id}:{uuid.uuid4()}"
    payload = build_payload(
        severity=SEVERITY_CRITICAL,
        title="Lodge test alert",
        message="This is a test alert sent from the Alert Channels admin page.",
        details={
            "channel_id": str(row.id),
            "channel_name": row.name,
            "source": "admin_alert_channels",
        },
        fingerprint=fingerprint,
        emitted_at=now,
    )
    headers = {"Content-Type": "application/json"}
    if row.auth_token_encrypted:
        token = decrypt_token(row.auth_token_encrypted)
        header_name = row.auth_header_name or "Authorization"
        headers[header_name] = f"Bearer {token}" if header_name == "Authorization" else token
    status_code, error = default_poster().post(
        row.url,
        json_body=payload,
        headers=headers,
        timeout=10.0,
    )
    delivered = error is None and status_code is not None and 200 <= status_code < 300
    return AlertDelivery(
        tenant_id=row.tenant_id,
        channel_id=row.id,
        fingerprint=fingerprint,
        severity=SEVERITY_CRITICAL,
        sent_at=now if delivered else None,
        status_code=status_code,
        error=(error[:500] if error else None),
    )


@router.get("", response_model=AlertChannelListResponse)
def list_alert_channels(
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> AlertChannelListResponse:
    tenant_id = get_tenant_id()
    with get_session() as session:
        rows = list_channels(session, tenant_id=tenant_id)
        last = _last_deliveries(session, rows)
        return AlertChannelListResponse(
            channels=[_to_read(r, last_delivery=last.get(r.id)) for r in rows]
        )


@router.post(
    "",
    response_model=AlertChannelRead,
    status_code=status.HTTP_201_CREATED,
)
def create_alert_channel(
    body: AlertChannelCreate,
    admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> AlertChannelRead:
    tenant_id = get_tenant_id()
    with get_session() as session:
        try:
            row = create_channel(
                session,
                name=body.name,
                url=body.url,
                enabled=body.enabled,
                min_severity=body.min_severity,
                auth_token=body.auth_token,
                auth_header_name=body.auth_header_name,
                description=body.description,
                created_by=parse_actor(admin),
                tenant_id=tenant_id,
            )
        except AlertChannelError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        session.commit()
        session.refresh(row)
        return _to_read(row)


@router.patch("/{channel_id}", response_model=AlertChannelRead)
def patch_alert_channel(
    channel_id: uuid.UUID,
    body: AlertChannelUpdate,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> AlertChannelRead:
    """Partial update. ``auth_token`` three-state:
    - field omitted → leave stored token alone
    - field present with a string → encrypt + store
    - field present with ``null`` → clear the token
    """
    payload = body.model_dump(exclude_unset=True)
    tenant_id = get_tenant_id()
    with get_session() as session:
        try:
            row = update_channel(
                session,
                channel_id,
                name=payload.get("name"),
                url=payload.get("url"),
                enabled=payload.get("enabled"),
                min_severity=payload.get("min_severity"),
                # Three-state on every field a PATCH caller might
                # legitimately want to null-out. Present-with-value
                # sets; present-with-null clears; absent leaves alone.
                auth_token=(payload["auth_token"] if "auth_token" in payload else UNSET),
                auth_header_name=(
                    payload["auth_header_name"] if "auth_header_name" in payload else UNSET
                ),
                description=(payload["description"] if "description" in payload else UNSET),
                tenant_id=tenant_id,
            )
        except AlertChannelError as exc:
            detail = str(exc)
            code = (
                status.HTTP_404_NOT_FOUND
                if "not found" in detail.lower()
                else status.HTTP_400_BAD_REQUEST
            )
            raise HTTPException(status_code=code, detail=detail) from exc
        session.commit()
        session.refresh(row)
        last = _last_deliveries(session, [row])
        return _to_read(row, last_delivery=last.get(row.id))


@router.post("/{channel_id}/test", response_model=AlertChannelTestResponse)
def test_alert_channel(
    channel_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> AlertChannelTestResponse:
    tenant_id = get_tenant_id()
    with get_session() as session:
        stmt = select(AlertChannel).where(col(AlertChannel.id) == channel_id)
        if tenant_id is None:
            stmt = stmt.where(col(AlertChannel.tenant_id).is_(None))
        else:
            stmt = stmt.where(col(AlertChannel.tenant_id) == tenant_id)
        row = session.execute(stmt).scalars().one_or_none()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Alert channel not found",
            )
        try:
            delivery = _send_test_delivery(row)
        except AlertChannelError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except Exception as exc:
            logger.warning(
                "Failed to send test alert for channel %s: %s",
                channel_id,
                type(exc).__name__,
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Could not send test alert",
            ) from exc
        session.add(delivery)
        session.commit()
        session.refresh(delivery)
        return AlertChannelTestResponse(delivery=AlertDeliveryRead.model_validate(delivery))


@router.delete("/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_alert_channel(
    channel_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
) -> None:
    tenant_id = get_tenant_id()
    with get_session() as session:
        try:
            delete_channel(session, channel_id, tenant_id=tenant_id)
        except AlertChannelError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        session.commit()
