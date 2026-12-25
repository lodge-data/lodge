"""Whose Twilio account a connection sends with, and from which sender.

``twilio`` connections carry the customer's account SID and auth token
(owned by one person, shared with projects, or by the organization, through
the normal connected-account sharing). ``lodge_sms`` connections carry nothing:
they send through the Lodge-paid Twilio subaccount a system administrator
set up for the tenant, and only while the tenant has an SMS funding policy.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlmodel import Session, select

from backend.core.connectors.providers.twilio.client import (
    SERVICE_SID_RE,
    TwilioAccount,
    normalize_phone,
)
from backend.core.connectors.providers.twilio.client import account_sid as validate_account_sid
from backend.core.connectors.security.crypto import decrypt_string, encrypt_string
from backend.models.tenants.tenant_config_overrides import TenantConfigOverride

#: The customer's own Twilio account.
TWILIO = "twilio"
#: Texting Lodge pays for, through a Lodge-owned subaccount for the tenant.
LODGE_SMS = "lodge_sms"
SMS_CONNECTOR_TYPES = (TWILIO, LODGE_SMS)
LODGE_KEY = "sms_funding.twilio"


@dataclass(frozen=True)
class TwilioSender:
    account: TwilioAccount
    sender: str
    payer: Literal["customer", "lodge"]


def sender_identity(value: Any) -> str:
    """A messaging service SID or an E.164 from-number."""
    text = str(value or "").strip()
    if SERVICE_SID_RE.fullmatch(text):
        return text
    try:
        return normalize_phone(text)
    except ValueError:
        raise ValueError(
            "Enter the messaging service SID (it starts with MG) or the Twilio number "
            "to send from, like +15551234567."
        ) from None


def validate_own_account(credentials: dict[str, Any], config: dict[str, Any]) -> None:
    """Refuse a Twilio connection that could never send, before it is saved."""
    TwilioAccount(
        str(credentials.get("account_sid", "")).strip(),
        str(credentials.get("auth_token", "")).strip(),
    )
    sender_identity(config.get("sender"))


class LodgeTwilioCredential(BaseModel):
    """The Lodge-owned Twilio subaccount that sends one funded tenant's messages.

    Each funded tenant gets its own subaccount and messaging service: US A2P
    10DLC registers the tenant's business as the sender's brand, and Twilio
    routes replies (including STOP) per messaging service, so a shared Lodge
    number could neither be registered nor route replies to the right tenant.
    """

    model_config = ConfigDict(extra="forbid")

    account_sid: str | None = Field(default=None, max_length=34)
    auth_token: SecretStr | None = Field(default=None, max_length=256)
    messaging_service_sid: str | None = Field(default=None, max_length=34)


def _dedicated_row(session: Session, tenant_id: uuid.UUID) -> TenantConfigOverride | None:
    return session.exec(
        select(TenantConfigOverride).where(
            TenantConfigOverride.tenant_id == tenant_id,
            TenantConfigOverride.key == LODGE_KEY,
        )
    ).first()


def save_lodge_credential(
    session: Session, tenant_id: uuid.UUID, value: LodgeTwilioCredential, actor: str
) -> None:
    row = _dedicated_row(session, tenant_id)
    previous = row.value if row is not None else {}
    token = value.auth_token.get_secret_value().strip() if value.auth_token else None
    account_sid = (value.account_sid or previous.get("account_sid") or "").strip()
    service = (value.messaging_service_sid or previous.get("messaging_service_sid") or "").strip()
    if token is None and "auth_token" not in previous:
        raise ValueError("A dedicated Twilio account needs its auth token")
    account_sid = validate_account_sid(account_sid)
    if not SERVICE_SID_RE.fullmatch(service):
        raise ValueError("A dedicated Twilio account needs a messaging service SID (MG...)")
    if row is None:
        row = TenantConfigOverride(tenant_id=tenant_id, key=LODGE_KEY)
    row.value = {
        "account_sid": account_sid,
        "auth_token": encrypt_string(token) if token else previous["auth_token"],
        "messaging_service_sid": service,
    }
    row.is_secret = True
    row.updated_by = actor
    row.updated_at = datetime.now(timezone.utc)
    session.add(row)


def lodge_credential_status(session: Session, tenant_id: uuid.UUID) -> dict[str, Any] | None:
    row = _dedicated_row(session, tenant_id)
    if row is None:
        return None
    return {
        "account_sid": row.value["account_sid"],
        "messaging_service_sid": row.value["messaging_service_sid"],
    }


def lodge_sender(session: Session, tenant_id: uuid.UUID) -> TwilioSender:
    """The Lodge-paid Twilio subaccount a system administrator set up for this tenant."""
    row = _dedicated_row(session, tenant_id)
    if row is None:
        raise ValueError(
            "Lodge-funded SMS is not set up for this organization. A system administrator "
            "adds its Twilio subaccount under the organization's SMS funding settings."
        )
    account = TwilioAccount(row.value["account_sid"], decrypt_string(row.value["auth_token"]))
    return TwilioSender(account, row.value["messaging_service_sid"], "lodge")


def connection_sender(
    session: Session, connector: Any, credentials: dict[str, Any]
) -> TwilioSender:
    config = connector.config_json or {}
    if connector.connector_type == LODGE_SMS:
        return lodge_sender(session, connector.tenant_id)
    account = TwilioAccount(
        str(credentials.get("account_sid", "")).strip(),
        str(credentials.get("auth_token", "")).strip(),
    )
    return TwilioSender(account, sender_identity(config.get("sender")), "customer")
