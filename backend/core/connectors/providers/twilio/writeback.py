"""Twilio SMS as a registered connector writer."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlmodel import Session

from backend.core.connectors.providers.twilio.client import (
    MAX_BODY_CHARS,
    OPTED_OUT_ERROR,
    TwilioClient,
    TwilioError,
    normalize_phone,
    segment_count,
)
from backend.core.connectors.providers.twilio.optouts import is_opted_out, record_consent
from backend.core.connectors.providers.twilio.senders import (
    SMS_CONNECTOR_TYPES,
    TwilioSender,
    connection_sender,
)
from backend.core.connectors.webhooks.urls import connector_callback_url
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteRecordType,
    register_writer,
    write_action,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt

MESSAGE = "Message"


def _write_error(exc: TwilioError, **details: Any) -> ConnectorWriteError:
    return ConnectorWriteError(
        str(exc),
        status_code=exc.status_code,
        response=exc.response,
        provider_details={
            "twilio_code": exc.code,
            "request_sent": exc.request_sent,
            "retry_after": exc.retry_after,
            **details,
        },
    )


def _message(record: dict[str, Any]) -> tuple[str, str, list[str]]:
    to = normalize_phone(record.get("to"))
    body = record.get("body") or ""
    media = record.get("media_urls") or []
    if not isinstance(body, str) or not isinstance(media, list):
        raise ValueError("A text message needs a body string and an optional list of media URLs.")
    if not body.strip() and not media:
        raise ValueError("A text message needs a body or media.")
    if len(body) > MAX_BODY_CHARS:
        raise ValueError(f"A text message body is limited to {MAX_BODY_CHARS} characters.")
    if len(media) > 10 or any(
        not isinstance(url, str) or not url.startswith("https://") for url in media
    ):
        raise ValueError("Media must be at most 10 public HTTPS URLs.")
    return to, body, media


def _connection(
    session: Session, context: WriteContext, connector_type: str
) -> tuple[ConnectorConfig, TwilioSender]:
    from backend.core.connectors.security.accounts import load_connector_credentials

    connector = session.get(ConnectorConfig, context.connector_id)
    if connector is None or connector.connector_type != connector_type:
        raise ConnectorWriteError("The texting connection is unavailable in this project.")
    credentials = load_connector_credentials(
        session,
        connector,
        actor_id=context.actor_id,
        action=write_action(connector_type, MESSAGE, "create"),
        background=context.background,
    )
    try:
        return connector, connection_sender(session, connector, credentials)
    except ValueError as exc:
        raise ConnectorWriteError(str(exc)) from exc


def _already_sent(
    client: TwilioClient,
    sender: TwilioSender,
    receipt: ConnectorWritebackReceipt,
    to: str,
    body: str,
) -> dict[str, Any] | None:
    """The message an uncertain earlier attempt delivered, if Twilio has it.

    Twilio has no idempotency key for messages, so a retry after a timeout
    first looks for a message to the same recipient, with the same body, from
    the same sender, created since this write was first attempted.
    """
    since = receipt.created_at - timedelta(minutes=1)
    for message in client.recent_messages(to=to, since=since):
        if (
            message.get("direction", "").startswith("outbound")
            and message.get("body") == body
            and sender.sender in (message.get("messaging_service_sid"), message.get("from"))
        ):
            return message
    return None


class TwilioWriter:
    record_types: tuple[WriteRecordType, ...] = (
        WriteRecordType(
            name=MESSAGE,
            operations=("create",),
            output_fields=("sid", "status"),
            action_labels=(("create", "Send text messages"),),
        ),
    )

    def __init__(self, connector_type: str) -> None:
        self.connector_type = connector_type

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        try:
            _message(record)
        except ValueError as exc:
            raise ConnectorWriteError(str(exc)) from exc

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str,
    ) -> str:
        # A text is keyed by the object it is about (the registry contract's
        # entity-style key), so ``request_key`` is accepted and unused.
        return target_key

    def account_identity(self, context: WriteContext) -> str:
        with context.session_factory() as session:
            _, sender = _connection(session, context, self.connector_type)
        return f"{sender.account.account_sid}:{sender.sender}"

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        from backend.modules.metering.admission import AdmissionRefused
        from backend.modules.metering.sms_funding import (
            admit_lodge_sms,
            attach_message,
            settle_lodge_sms,
        )

        to, body, media = _message(record)
        segments = segment_count(body) if body else 1
        with context.session_factory() as session:
            connector, sender = _connection(session, context, self.connector_type)
            if is_opted_out(session, connector.tenant_id, sender.sender, to):
                raise ConnectorWriteError(
                    f"{to} replied STOP to this sender; Lodge will not text them until they "
                    "reply START.",
                    provider_details={"opted_out": True},
                )
            receipt = session.get(ConnectorWritebackReceipt, uuid.UUID(request_id))
            client = TwilioClient(sender.account)
            if receipt is not None and (receipt.last_failure or {}).get("request_sent"):
                try:
                    earlier = _already_sent(client, sender, receipt, to, body)
                except TwilioError as exc:
                    raise _write_error(exc) from exc
                if earlier is not None:
                    return {**earlier, "segments": segments, "payer": sender.payer}
            admission = None
            tenant_id = connector.tenant_id
            if sender.payer == "lodge":
                if tenant_id is None:
                    raise ConnectorWriteError("Lodge texting belongs to an organization.")
                try:
                    admission = admit_lodge_sms(
                        session,
                        tenant_id=tenant_id,
                        project_id=connector.project_id,
                        segments=segments,
                        details={"connector_id": str(connector.id), "receipt_id": request_id},
                    )
                except AdmissionRefused as exc:
                    raise ConnectorWriteError(
                        "Lodge-funded SMS is paused for this organization: "
                        + (
                            "it is not enabled."
                            if exc.reason == "lodge_sms_not_enabled"
                            else "this month's included amount is used up."
                        ),
                        provider_details={"admission": exc.reason},
                    ) from exc
                session.commit()
            if context.before_write is not None:
                context.before_write()
            try:
                result = client.send_message(
                    to=to,
                    body=body,
                    sender=sender.sender,
                    status_callback=connector_callback_url(connector.id, "twilio/status"),
                    media_urls=media,
                )
            except TwilioError as exc:
                if admission is not None and tenant_id is not None and not exc.request_sent:
                    settle_lodge_sms(
                        session,
                        admission_id=admission.id,
                        tenant_id=tenant_id,
                        price_usd=None,
                        sent=False,
                    )
                if exc.code == OPTED_OUT_ERROR:
                    record_consent(
                        session,
                        tenant_id=connector.tenant_id,
                        connector_id=connector.id,
                        sender=sender.sender,
                        phone=to,
                        opted_out=True,
                        reason=f"twilio_{OPTED_OUT_ERROR}",
                    )
                session.commit()
                raise _write_error(exc) from exc
            if admission is not None and tenant_id is not None:
                attach_message(session, admission.id, tenant_id, result["sid"])
                session.commit()
            return {**result, "segments": segments, "payer": sender.payer}


for _connector_type in SMS_CONNECTOR_TYPES:
    register_writer(TwilioWriter(_connector_type))
