"""The per-sender STOP/START ledger Lodge keeps in step with Twilio."""

from __future__ import annotations

import uuid

from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, select

from backend.models.base import utcnow
from backend.models.connectors.sms_opt_outs import SmsOptOut

STOP_WORDS = frozenset({"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "END", "QUIT", "OPTOUT"})
START_WORDS = frozenset({"START", "YES", "UNSTOP", "OPTIN"})


def is_opted_out(session: Session, tenant_id: uuid.UUID | None, sender: str, phone: str) -> bool:
    row = session.exec(
        select(SmsOptOut).where(
            SmsOptOut.tenant_id == tenant_id,
            SmsOptOut.sender == sender,
            SmsOptOut.phone_number == phone,
        )
    ).first()
    return bool(row and row.opted_out)


def record_consent(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    connector_id: uuid.UUID | None,
    sender: str,
    phone: str,
    opted_out: bool,
    reason: str,
) -> None:
    values = {
        "id": uuid.uuid4(),
        "tenant_id": tenant_id,
        "connector_id": connector_id,
        "sender": sender,
        "phone_number": phone,
        "opted_out": opted_out,
        "reason": reason[:64],
        "updated_at": utcnow(),
    }
    session.execute(
        insert(SmsOptOut)
        .values(**values)
        .on_conflict_do_update(
            constraint="uq_sms_opt_out_recipient",
            set_={
                key: values[key] for key in ("opted_out", "reason", "connector_id", "updated_at")
            },
        )
    )


def keyword_consent(opt_out_type: str | None, body: str | None) -> bool | None:
    """True for an opt-out reply, False for an opt-in, None for anything else.

    Twilio Advanced Opt-Out reports ``OptOutType``; without it, fall back to
    the standard carrier keywords as the whole message.
    """
    kind = (opt_out_type or "").strip().upper()
    if kind == "STOP":
        return True
    if kind == "START":
        return False
    if kind:
        return None
    word = (body or "").strip().upper()
    if word in STOP_WORDS:
        return True
    if word in START_WORDS:
        return False
    return None
