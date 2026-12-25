"""Settle Lodge-funded SMS reservations to the price Twilio reports."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlmodel import Session

from backend.core.connectors.providers.twilio.client import (
    FINAL_STATUSES,
    TwilioClient,
    TwilioError,
)
from backend.core.connectors.providers.twilio.senders import lodge_sender
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.metering.sms_funding import (
    PRICE_WAIT,
    settle_lodge_sms,
    unsettled_lodge_sms,
)

logger = logging.getLogger(__name__)

#: Twilio does not charge for a message it could not hand to a carrier.
UNCHARGED_STATUSES = frozenset({"failed", "canceled"})


def settlement(message: dict[str, Any] | None, age: timedelta) -> tuple[Any, bool] | None:
    """``(price, sent)`` to settle at, or None to keep waiting.

    ``message`` is None when the send's outcome was never known (Twilio did
    not answer): hold the reservation until the price window closes, then
    charge the estimate rather than guess the message away.
    """
    if message is None:
        return (None, True) if age >= PRICE_WAIT else None
    status, price = message.get("status"), message.get("price")
    if status in UNCHARGED_STATUSES and not price:
        return None, False
    if (status in FINAL_STATUSES and price is not None) or age >= PRICE_WAIT:
        return price, True
    return None


def run_scheduled_sms_settlement(session: Session) -> None:
    settled = 0
    clients: dict[uuid.UUID, TwilioClient] = {}
    for row in unsettled_lodge_sms(session, older_than=timedelta(minutes=2)):
        age = datetime.now(timezone.utc) - row.started_at
        sid = row.details.get("message_sid")
        try:
            with tenant_scope(row.tenant_id):
                message = None
                if sid is not None:
                    if row.tenant_id not in clients:
                        clients[row.tenant_id] = TwilioClient(
                            lodge_sender(session, row.tenant_id).account
                        )
                    message = clients[row.tenant_id].fetch_message(sid)
                outcome = settlement(message, age)
                if outcome is None:
                    continue
                price, sent = outcome
                settle_lodge_sms(
                    session,
                    admission_id=row.id,
                    tenant_id=row.tenant_id,
                    price_usd=price,
                    sent=sent,
                )
                session.commit()
                settled += 1
        except (TwilioError, ValueError):
            session.rollback()
            logger.exception("SMS price settlement deferred for admission %s", row.id)
    if settled:
        logger.info("Settled %d Lodge-funded SMS reservations", settled)
