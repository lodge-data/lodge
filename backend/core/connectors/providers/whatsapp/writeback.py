"""Reviewed WhatsApp messages: free-form replies and approved template messages.

WhatsApp allows a free-form message only within 24 hours of the person's last
message to the business; anything else must be a template Meta approved. The
two are separate record types so a connection can be granted replies without
being granted business-initiated (and billed) template sends.

Meta documents no idempotency key and no message history to look a send up
in, so writes are dispatch-fenced: a send whose outcome is uncertain is never
repeated automatically.
"""

from __future__ import annotations

from typing import Any

from backend.core.connectors.providers.twilio.optouts import is_opted_out
from backend.core.connectors.providers.whatsapp.client import (
    LANGUAGE_RE,
    MAX_TEXT_CHARS,
    TEMPLATE_NAME_RE,
    WhatsAppError,
    account,
    graph_request,
    normalize_phone,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteField,
    WriteRecordType,
    register_writer,
    write_action,
)
from backend.core.connectors.writers.connection import write_connection

CONNECTOR_TYPE = "whatsapp"
MESSAGE = "Message"
TEMPLATE_MESSAGE = "TemplateMessage"

_TO = WriteField(
    "to",
    "Recipient phone number in international format, like +15551234567.",
    required_for=("create",),
    label="To",
)


def _refused(message: str) -> ConnectorWriteError:
    return ConnectorWriteError(message, provider_details={"definitely_not_sent": True})


def _text(record: dict[str, Any], name: str, label: str, limit: int) -> str:
    value = record.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ConnectorWriteError(f"{label} must be text of 1 to {limit:,} characters.")
    return value


# validate_write has already refused unknown record types and operations.
_ALLOWED_FIELDS = {
    MESSAGE: {"to", "body"},
    TEMPLATE_MESSAGE: {"to", "template", "language", "parameters"},
}


def _payload(record_type: str, record: dict[str, Any]) -> dict[str, Any]:
    """The Cloud API message body for a record of a type the registry accepted."""
    if set(record) - _ALLOWED_FIELDS[record_type]:
        raise ConnectorWriteError("Unsupported WhatsApp message fields.")
    try:
        to = normalize_phone(record.get("to"))
    except ValueError as exc:
        raise ConnectorWriteError(str(exc)) from exc
    base = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to}
    if record_type == MESSAGE:
        body = _text(record, "body", "Message", MAX_TEXT_CHARS)
        return {**base, "type": "text", "text": {"body": body, "preview_url": False}}
    name = record.get("template")
    if not isinstance(name, str) or not TEMPLATE_NAME_RE.fullmatch(name):
        raise ConnectorWriteError(
            "Template must be the template's name as Meta shows it: lowercase letters, "
            "digits, and underscores."
        )
    language = record.get("language")
    if not isinstance(language, str) or not LANGUAGE_RE.fullmatch(language):
        raise ConnectorWriteError("Language must be the template's language code, like en_US.")
    parameters = record.get("parameters", [])
    if not isinstance(parameters, list) or any(
        not isinstance(value, str) or not value.strip() for value in parameters
    ):
        raise ConnectorWriteError("Each template value must be nonempty text, one per line.")
    template: dict[str, Any] = {"name": name, "language": {"code": language}}
    if parameters:
        template["components"] = [
            {"type": "body", "parameters": [{"type": "text", "text": v} for v in parameters]}
        ]
    return {**base, "type": "template", "template": template}


class WhatsAppWriter:
    connector_type = CONNECTOR_TYPE
    requires_dispatch_fence = True
    record_types: tuple[WriteRecordType, ...] = (
        WriteRecordType(
            name=MESSAGE,
            label="WhatsApp reply",
            operations=("create",),
            output_fields=("id", "wa_id"),
            action_labels=(("create", "Send WhatsApp replies"),),
            fields=(
                _TO,
                WriteField(
                    "body",
                    "Text to send, up to 4,096 characters. WhatsApp delivers it only within "
                    "24 hours of the person's last message to you.",
                    required_for=("create",),
                    label="Message",
                ),
            ),
        ),
        WriteRecordType(
            name=TEMPLATE_MESSAGE,
            label="WhatsApp template message",
            operations=("create",),
            output_fields=("id", "wa_id", "message_status"),
            action_labels=(("create", "Send WhatsApp template messages"),),
            fields=(
                _TO,
                WriteField(
                    "template",
                    "Name of a template Meta approved, as shown in WhatsApp Manager.",
                    required_for=("create",),
                    label="Template",
                ),
                WriteField(
                    "language",
                    "The template's language code, like en_US.",
                    required_for=("create",),
                    label="Language",
                ),
                WriteField(
                    "parameters",
                    "Values for the template's {{1}}, {{2}}, ... placeholders, one per line, "
                    "in order.",
                    kind="list",
                    label="Template values",
                ),
            ),
        ),
    )

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        _payload(record_type, record)

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str,
    ) -> str:
        # Every request is a new message; a repeated request is the same send.
        return request_key

    def account_identity(self, context: WriteContext) -> str:
        connection = write_connection(context, CONNECTOR_TYPE, "read")
        try:
            return account(connection.secrets, connection.config).sender
        except ValueError as exc:
            raise _refused(str(exc)) from exc

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        del request_id
        payload = _payload(record_type, record)
        try:
            connection = write_connection(
                context, CONNECTOR_TYPE, write_action(CONNECTOR_TYPE, record_type, operation)
            )
            sender = account(connection.secrets, connection.config)
        except ConnectorWriteError as exc:
            exc.provider_details["definitely_not_sent"] = True
            raise
        except ValueError as exc:
            raise _refused(f"Reconnect WhatsApp: {exc}") from exc
        with context.session_factory() as session:
            if is_opted_out(session, context.tenant_id, sender.sender, payload["to"]):
                raise ConnectorWriteError(
                    f"{payload['to']} replied STOP to this WhatsApp number. Lodge will not "
                    "message them until they reply START.",
                    provider_details={"opted_out": True, "definitely_not_sent": True},
                )
        try:
            result = graph_request(
                "POST",
                f"{sender.phone_number_id}/messages",
                sender.access_token,
                body=payload,
                before_send=context.before_write,
            )
        except WhatsAppError as exc:
            raise ConnectorWriteError(
                str(exc),
                status_code=exc.status_code,
                response=exc.response,
                provider_details={
                    "meta_code": exc.code,
                    "definitely_not_sent": not exc.request_sent,
                },
            ) from exc
        messages = result.get("messages")
        first = messages[0] if isinstance(messages, list) and messages else None
        if not isinstance(first, dict) or not isinstance(first.get("id"), str):
            raise ConnectorWriteError(
                "Meta accepted the message without a message ID. Check WhatsApp before "
                "sending again.",
                response=result,
            )
        contacts = result.get("contacts")
        contact = contacts[0] if isinstance(contacts, list) and contacts else {}
        return {
            "id": first["id"],
            "wa_id": contact.get("wa_id") if isinstance(contact, dict) else None,
            "message_status": first.get("message_status", "accepted"),
        }


register_writer(WhatsAppWriter())
