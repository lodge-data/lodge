"""Twilio SMS: sending rules, consent, the Lodge subaccount, invoicing, and errors."""

from datetime import datetime, timezone

import pytest

from backend.core.connectors.providers.twilio import client as twilio_client
from backend.core.connectors.providers.twilio.client import (
    TwilioAccount,
    TwilioError,
    segment_count,
    signature,
    valid_signature,
)
from backend.core.connectors.providers.twilio.optouts import (
    keyword_consent,
)
from backend.core.connectors.providers.twilio.senders import (
    LodgeTwilioCredential,
    lodge_sender,
    save_lodge_credential,
    validate_own_account,
)
from backend.core.connectors.sources.twilio import LodgeSmsSource
from backend.core.connectors.writers import (
    ConnectorWriteError,
    get_writer,
)
from backend.models.tenants.tenants import Tenant
from backend.tests.unit.misc.twilio_sms_test_helpers import (
    LODGE_SERVICE,
    LODGE_SID,
    ORIGIN,
    RECIPIENT,
    SERVICE,
    SID,
    TOKEN,
    fund,
)

# Pure rules -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "segments"),
    [
        ("a" * 160, 1),
        ("a" * 161, 2),
        ("a" * 306, 2),
        ("a" * 307, 3),
        ("[" * 80, 1),  # extended GSM characters count twice
        ("[" * 81, 2),
        ("é" * 160, 1),  # é is in GSM-7
        ("ü" * 70 + "😀", 2),  # emoji forces UCS-2; it is two code units
        ("ш" * 70, 1),
        ("ш" * 71, 2),
    ],
)
def test_segment_count(body, segments):
    assert segment_count(body) == segments


def test_signature_covers_url_and_every_field_in_any_order():
    params = {"From": RECIPIENT, "Body": "STOP", "AccountSid": SID}
    url = ORIGIN + "/api/connectors/x/twilio/inbound"
    header = signature(TOKEN, url, params)
    assert valid_signature(TOKEN, url, dict(reversed(list(params.items()))), header)
    assert not valid_signature(TOKEN, url, {**params, "Body": "START"}, header)
    assert not valid_signature(TOKEN, url + "?x=1", params, header)
    assert not valid_signature("u" * 32, url, params, header)
    assert not valid_signature(TOKEN, url, params, "")


@pytest.mark.parametrize(
    ("kind", "body", "expected"),
    [
        ("STOP", "anything", True),
        ("START", "", False),
        ("HELP", "help", None),
        ("", " stop ", True),
        ("", "Unsubscribe", True),
        ("", "start", False),
        ("", "stop texting me please", None),
    ],
)
def test_keyword_consent(kind, body, expected):
    assert keyword_consent(kind, body) is expected


def test_connection_rules():
    validate_own_account({"account_sid": SID, "auth_token": TOKEN}, {"sender": "+1 (555) 111-2222"})
    with pytest.raises(ValueError, match="AC"):
        validate_own_account({"account_sid": "nope", "auth_token": TOKEN}, {"sender": SERVICE})
    with pytest.raises(ValueError, match="send from"):
        validate_own_account({"account_sid": SID, "auth_token": TOKEN}, {"sender": "123"})
    LodgeSmsSource({}, {})
    with pytest.raises(ValueError, match="no Twilio account details"):
        LodgeSmsSource({"account_sid": SID}, {})


def test_lodge_texting_needs_the_organization_funded(db_session, project):
    with pytest.raises(ValueError, match="not turned on"):
        LodgeSmsSource.check_project_eligibility(db_session, project)
    fund(db_session, project.tenant_id)
    LodgeSmsSource.check_project_eligibility(db_session, project)


@pytest.mark.parametrize("connector_type", ["twilio", "lodge_sms"])
def test_writer_contract(connector_type):
    from backend.core.connectors.writers import write_actions

    writer = get_writer(connector_type)
    assert [kind.name for kind in writer.record_types] == ["Message"]
    assert write_actions(connector_type) == [f"{connector_type}.Message.create"]
    for record, match in (
        ({"to": "555", "body": "x"}, "international"),
        ({"to": RECIPIENT, "body": " "}, "body or media"),
        ({"to": RECIPIENT, "body": "x" * 1601}, "1600"),
        ({"to": RECIPIENT, "body": "x", "media_urls": ["http://a"]}, "HTTPS"),
    ):
        with pytest.raises(ConnectorWriteError, match=match):
            writer.validate("Message", "create", record)


# Lodge subaccount -------------------------------------------------------------


def test_lodge_sender_requires_the_tenant_subaccount(db_session, project):
    with pytest.raises(ValueError, match="not set up"):
        lodge_sender(db_session, project.tenant_id)
    with pytest.raises(ValueError, match="auth token"):
        save_lodge_credential(
            db_session,
            project.tenant_id,
            LodgeTwilioCredential(account_sid=LODGE_SID, messaging_service_sid=LODGE_SERVICE),
            "sysadmin",
        )
    with pytest.raises(ValueError, match="messaging service"):
        save_lodge_credential(
            db_session,
            project.tenant_id,
            LodgeTwilioCredential(account_sid=LODGE_SID, auth_token=TOKEN),
            "sysadmin",
        )
    fund(db_session, project.tenant_id)
    sender = lodge_sender(db_session, project.tenant_id)
    assert (sender.account.account_sid, sender.sender, sender.payer) == (
        LODGE_SID,
        LODGE_SERVICE,
        "lodge",
    )
    # Rotating only the token keeps the account and service.
    save_lodge_credential(
        db_session,
        project.tenant_id,
        LodgeTwilioCredential(auth_token="n" * 32),
        "sysadmin",
    )
    assert lodge_sender(db_session, project.tenant_id).account.auth_token == "n" * 32


def test_invoice_bills_sms_overage_at_cost(db_session, project):
    from backend.modules.metering.invoices import rate_month
    from backend.modules.metering.sms_funding import admit_lodge_sms, settle_lodge_sms

    fund(db_session, project.tenant_id, included_monthly_usd=0.01, after_allowance="bill")
    for _ in range(3):
        admission = admit_lodge_sms(
            db_session, tenant_id=project.tenant_id, project_id=project.id, segments=1, details={}
        )
        settle_lodge_sms(
            db_session,
            admission_id=admission.id,
            tenant_id=project.tenant_id,
            price_usd="-0.00790",
            sent=True,
        )
    db_session.commit()
    tenant = db_session.get(Tenant, project.tenant_id)
    lines = rate_month(db_session, tenant, datetime.now(timezone.utc)).lines
    sms = next(line for line in lines if line["kind"] == "sms")
    assert (sms["used_microusd"], sms["overage_microusd"]) == (23_700, 13_700)
    assert sms["amount_microusd"] == 10_000  # $0.01 after rounding to cents


def test_account_is_validated():
    with pytest.raises(ValueError):
        TwilioAccount("AC" + "a" * 32, "short")


def test_common_twilio_errors_say_how_to_fix_them(monkeypatch):
    import httpx

    def reply(request):
        return httpx.Response(401, json={"code": 20003, "message": "Authenticate"})

    transport = httpx.MockTransport(reply)
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=transport, **kw))
    client = twilio_client.TwilioClient(TwilioAccount(SID, TOKEN))
    with pytest.raises(TwilioError) as caught:
        client.fetch_message("SM" + "7" * 32)
    assert "Copy both again from Account Info" in str(caught.value)
    assert caught.value.code == 20003 and caught.value.status_code == 401
