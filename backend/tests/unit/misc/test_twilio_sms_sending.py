"""Twilio SMS sending: own account, opt-outs, uncertain sends, Lodge funding, settlement."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from sqlmodel import select

from backend.core.connectors.providers.twilio import client as twilio_client
from backend.core.connectors.providers.twilio.client import (
    TwilioError,
)
from backend.core.connectors.providers.twilio.optouts import (
    is_opted_out,
    record_consent,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    get_writer,
    write_record,
)
from backend.models.usage.admissions import UsageAdmission
from backend.tests.unit.misc.twilio_sms_test_helpers import (
    LODGE_SERVICE,
    ORIGIN,
    RECIPIENT,
    SERVICE,
    connection,
    context,
    fund,
    message,
)


@pytest.fixture
def https_origin(monkeypatch):
    monkeypatch.setattr("backend.core.wopi.origin.public_origin", lambda: ORIGIN)


# Sending ----------------------------------------------------------------------


def test_send_from_own_account(db_session, session_factory, project, monkeypatch, https_origin):
    row = connection(db_session, project)
    sent = Mock(return_value=message())
    monkeypatch.setattr(twilio_client.TwilioClient, "send_message", lambda self, **kw: sent(**kw))
    result = write_record(
        get_writer(row.connector_type),
        context(session_factory, project, row),
        record_type="Message",
        operation="create",
        record={"to": "+1 555 123 4567", "body": "Hello"},
        key="athlete-1",
    )
    assert result["sid"].startswith("SM") and result["payer"] == "customer"
    assert sent.call_args.kwargs == {
        "to": RECIPIENT,
        "body": "Hello",
        "sender": SERVICE,
        "status_callback": f"{ORIGIN}/api/connectors/{row.id}/twilio/status",
        "media_urls": [],
    }
    assert not db_session.exec(select(UsageAdmission)).all()


def test_opted_out_recipient_is_never_sent(db_session, session_factory, project, monkeypatch):
    row = connection(db_session, project)
    record_consent(
        db_session,
        tenant_id=project.tenant_id,
        connector_id=row.id,
        sender=SERVICE,
        phone=RECIPIENT,
        opted_out=True,
        reason="STOP",
    )
    db_session.commit()
    sent = Mock()
    monkeypatch.setattr(twilio_client.TwilioClient, "send_message", sent)
    with pytest.raises(ConnectorWriteError, match="replied STOP"):
        write_record(
            get_writer(row.connector_type),
            context(session_factory, project, row),
            record_type="Message",
            operation="create",
            record={"to": RECIPIENT, "body": "Hello"},
            key="athlete-1",
        )
    sent.assert_not_called()


def test_twilio_opt_out_error_is_recorded(db_session, session_factory, project, monkeypatch):
    row = connection(db_session, project)

    def refuse(self, **kwargs):
        raise TwilioError("blocked", status_code=400, code=21610)

    monkeypatch.setattr(twilio_client.TwilioClient, "send_message", refuse)
    with pytest.raises(ConnectorWriteError, match="blocked"):
        write_record(
            get_writer(row.connector_type),
            context(session_factory, project, row),
            record_type="Message",
            operation="create",
            record={"to": RECIPIENT, "body": "Hello"},
            key="athlete-1",
        )
    db_session.expire_all()
    assert is_opted_out(db_session, project.tenant_id, SERVICE, RECIPIENT)


def test_uncertain_send_is_found_not_repeated(db_session, session_factory, project, monkeypatch):
    row = connection(db_session, project)
    attempts = []

    def flaky(self, **kwargs):
        attempts.append(kwargs)
        raise TwilioError("timeout", request_sent=True)

    monkeypatch.setattr(twilio_client.TwilioClient, "send_message", flaky)
    args = dict(
        record_type="Message",
        operation="create",
        record={"to": RECIPIENT, "body": "Hello"},
        key="athlete-1",
    )
    writer, ctx = get_writer(row.connector_type), context(session_factory, project, row)
    with pytest.raises(ConnectorWriteError, match="timeout"):
        write_record(writer, ctx, **args)
    earlier = message(date_created="Mon, 19 Oct 2099 15:00:00 +0000")
    monkeypatch.setattr(
        twilio_client.TwilioClient,
        "recent_messages",
        lambda self, *, to, since: [message(body="Other"), earlier],
    )
    assert write_record(writer, ctx, **args)["sid"] == earlier["sid"]
    assert len(attempts) == 1


def test_lodge_funded_send_reserves_then_settles(
    db_session, session_factory, project, monkeypatch, https_origin
):
    from backend.core.ops.tasks.metering.sms_settlement import run_scheduled_sms_settlement

    row = connection(db_session, project, lodge=True)
    writer, ctx = get_writer(row.connector_type), context(session_factory, project, row)
    args = dict(record_type="Message", operation="create", record={"to": RECIPIENT, "body": "Hi"})
    with pytest.raises(ConnectorWriteError, match="not enabled|not set up"):
        write_record(writer, ctx, key="one", **args)

    fund(db_session, project.tenant_id, reservation_usd_per_segment=0.02)
    sent = Mock(return_value=message(messaging_service_sid=LODGE_SERVICE))
    monkeypatch.setattr(twilio_client.TwilioClient, "send_message", lambda self, **kw: sent(**kw))
    result = write_record(writer, ctx, key="two", **args)
    assert result["payer"] == "lodge"
    assert sent.call_args.kwargs["sender"] == LODGE_SERVICE
    admission = db_session.exec(select(UsageAdmission)).one()
    assert admission.reserved == 20_000 and admission.actual is None
    assert admission.details["message_sid"] == result["sid"]

    admission.started_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    db_session.add(admission)
    db_session.commit()
    monkeypatch.setattr(
        twilio_client.TwilioClient,
        "fetch_message",
        lambda self, sid: message(status="delivered", price="-0.00790"),
    )
    run_scheduled_sms_settlement(db_session)
    db_session.refresh(admission)
    assert admission.actual == 7_900 and admission.details["pricing_known"] is True


def test_lodge_funding_pauses_when_the_allowance_is_used(
    db_session, session_factory, project, monkeypatch
):
    row = connection(db_session, project, lodge=True)
    fund(db_session, project.tenant_id, included_monthly_usd=0.03, reservation_usd_per_segment=0.02)
    monkeypatch.setattr(twilio_client.TwilioClient, "send_message", lambda self, **kw: message())
    writer, ctx = get_writer(row.connector_type), context(session_factory, project, row)
    args = dict(record_type="Message", operation="create", record={"to": RECIPIENT, "body": "Hi"})
    write_record(writer, ctx, key="one", **args)
    with pytest.raises(ConnectorWriteError, match="included amount is used up"):
        write_record(writer, ctx, key="two", **args)

    fund(db_session, project.tenant_id, included_monthly_usd=0.03, after_allowance="bill")
    assert write_record(writer, ctx, key="three", **args)["payer"] == "lodge"


def test_send_refused_before_twilio_costs_nothing(
    db_session, session_factory, project, monkeypatch
):
    row = connection(db_session, project, lodge=True)
    fund(db_session, project.tenant_id)

    def refuse(self, **kwargs):
        raise TwilioError("bad number", status_code=400, code=21211)

    monkeypatch.setattr(twilio_client.TwilioClient, "send_message", refuse)
    with pytest.raises(ConnectorWriteError):
        write_record(
            get_writer(row.connector_type),
            context(session_factory, project, row),
            record_type="Message",
            operation="create",
            record={"to": RECIPIENT, "body": "Hi"},
            key="one",
        )
    db_session.expire_all()
    admission = db_session.exec(select(UsageAdmission)).one()
    assert (admission.actual, admission.status) == (0, "failed")


@pytest.mark.parametrize(
    ("status", "price", "age", "expected"),
    [
        ("failed", None, 10, 0),
        ("sent", None, 10, None),  # not final yet: keep waiting
        ("sent", None, 60 * 25, 20_000),  # never priced: settle at the estimate
    ],
)
def test_settlement_outcomes(db_session, project, monkeypatch, status, price, age, expected):
    from backend.core.ops.tasks.metering.sms_settlement import run_scheduled_sms_settlement
    from backend.modules.metering.sms_funding import admit_lodge_sms

    fund(db_session, project.tenant_id)
    admission = admit_lodge_sms(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        segments=1,
        details={"message_sid": "SM" + "2" * 32},
    )
    admission.started_at = datetime.now(timezone.utc) - timedelta(minutes=age)
    db_session.add(admission)
    db_session.commit()
    monkeypatch.setattr(
        twilio_client.TwilioClient,
        "fetch_message",
        lambda self, sid: message(status=status, price=price),
    )
    run_scheduled_sms_settlement(db_session)
    db_session.refresh(admission)
    assert admission.actual == expected
