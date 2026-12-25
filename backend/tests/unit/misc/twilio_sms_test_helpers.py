"""Shared rows and fixtures for the Twilio SMS tests."""

from backend.core.connectors.providers.twilio.senders import (
    LodgeTwilioCredential,
    save_lodge_credential,
)
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.writers import (
    WriteContext,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.tenants.tenants import Tenant

SID = "AC" + "a" * 32
TOKEN = "t" * 32
SERVICE = "MG" + "b" * 32
LODGE_SID = "AC" + "c" * 32
LODGE_SERVICE = "MG" + "d" * 32
RECIPIENT = "+15551234567"
ORIGIN = "https://lodge.example"


def message(sid="SM" + "1" * 32, **fields):
    return {
        "sid": sid,
        "status": "queued",
        "to": RECIPIENT,
        "body": "Hello",
        "messaging_service_sid": SERVICE,
        "direction": "outbound-api",
        "date_created": "Mon, 19 Oct 2026 15:00:00 +0000",
        **fields,
    }


def connection(db_session, project, *, lodge=False):
    credentials = {} if lodge else {"account_sid": SID, "auth_token": TOKEN}
    config = {} if lodge else {"sender": SERVICE}
    row = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="lodge_sms" if lodge else "twilio",
        display_name="Texts",
        credentials_encrypted=encrypt_credentials(credentials),
        config_json=config,
        status="active",
    )
    db_session.add(row)
    db_session.commit()
    return row


def context(session_factory, project, row):
    return WriteContext(
        session_factory=session_factory,
        connector_id=row.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        background=False,
    )


def fund(db_session, tenant_id, **policy):
    tenant = db_session.get(Tenant, tenant_id)
    tenant.settings_json = {
        **(tenant.settings_json or {}),
        "sms_funding": {"included_monthly_usd": 1, **policy},
    }
    db_session.add(tenant)
    save_lodge_credential(
        db_session,
        tenant_id,
        LodgeTwilioCredential(
            account_sid=LODGE_SID, auth_token=TOKEN, messaging_service_sid=LODGE_SERVICE
        ),
        "sysadmin",
    )
    db_session.commit()
