"""DocuSign envelopes as a registered connector writer.

Create sends an envelope from a server template with the reviewed recipient
roles and tab values. Update voids a sent envelope with a reason; DocuSign
does not let an integration edit a sent envelope's documents or signers.
"""

from __future__ import annotations

from typing import Any

from backend.core.connectors.providers.docusign.client import (
    REQUEST_MARKER,
    DocuSignClient,
    DocuSignError,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteRecordType,
    register_writer,
    write_action,
)

CREATE_FIELDS = frozenset(
    {"templateId", "templateRoles", "emailSubject", "emailBlurb", "status", "customFields"}
)
UPDATE_FIELDS = frozenset({"envelopeId", "voidedReason"})


def _client(context: WriteContext) -> DocuSignClient:
    return DocuSignClient(
        session_factory=context.session_factory,
        connector_id=context.connector_id,
        project_id=context.project_id,
        tenant_id=context.tenant_id,
        actor_id=context.actor_id,
        background=context.background,
        before_write=context.before_write,
    )


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_role(role: Any) -> None:
    if not isinstance(role, dict) or not all(
        _text(role.get(key)) for key in ("roleName", "name", "email")
    ):
        raise ConnectorWriteError("Each template role needs a roleName, name, and email.")
    values = role.get("tabValues", {})
    if not isinstance(values, dict) or any(
        not _text(label) or not isinstance(value, (str, int, float))
        for label, value in values.items()
    ):
        raise ConnectorWriteError("tabValues must map each tab label to a text or number value.")
    if "tabs" in role and not isinstance(role["tabs"], dict):
        raise ConnectorWriteError("tabs must use DocuSign's tabs object.")


def _validate_create(record: dict[str, Any]) -> None:
    unknown = set(record) - CREATE_FIELDS
    if unknown:
        raise ConnectorWriteError(f"Unsupported envelope fields: {', '.join(sorted(unknown))}.")
    if not _text(record.get("templateId")):
        raise ConnectorWriteError("Choose the DocuSign template to send (templateId).")
    roles = record.get("templateRoles")
    if not isinstance(roles, list) or not roles:
        raise ConnectorWriteError("Name at least one recipient in templateRoles.")
    for role in roles:
        _validate_role(role)
    if record.get("status", "sent") not in ("sent", "created"):
        raise ConnectorWriteError("status must be sent (send now) or created (save as draft).")
    fields = record.get("customFields", {})
    if not isinstance(fields, dict):
        raise ConnectorWriteError("customFields must use DocuSign's custom fields object.")
    for field in fields.get("textCustomFields", []):
        if isinstance(field, dict) and field.get("name") == REQUEST_MARKER:
            raise ConnectorWriteError(f"{REQUEST_MARKER} is reserved for Lodge delivery tracking.")


def _validate_void(record: dict[str, Any]) -> None:
    if set(record) - UPDATE_FIELDS:
        raise ConnectorWriteError("Voiding an envelope takes only envelopeId and voidedReason.")
    if not _text(record.get("envelopeId")) or not _text(record.get("voidedReason")):
        raise ConnectorWriteError("Voiding requires the envelopeId and a voidedReason.")


def _role_body(role: dict[str, Any]) -> dict[str, Any]:
    body = {key: value for key, value in role.items() if key != "tabValues"}
    values = role.get("tabValues") or {}
    if values:
        tabs = dict(body.get("tabs") or {})
        tabs["textTabs"] = [
            *tabs.get("textTabs", []),
            *({"tabLabel": label, "value": str(value)} for label, value in values.items()),
        ]
        body["tabs"] = tabs
    return body


def envelope_body(record: dict[str, Any], request_id: str) -> dict[str, Any]:
    fields = dict(record.get("customFields") or {})
    fields["textCustomFields"] = [
        *fields.get("textCustomFields", []),
        {"name": REQUEST_MARKER, "value": request_id, "show": "false", "required": "false"},
    ]
    body = {key: value for key, value in record.items() if key != "templateRoles"}
    body.update(
        status=record.get("status", "sent"),
        templateRoles=[_role_body(role) for role in record["templateRoles"]],
        customFields=fields,
    )
    return body


class DocuSignWriter:
    connector_type = "docusign"
    record_types: tuple[WriteRecordType, ...] = (
        WriteRecordType(
            name="Envelope", operations=("create", "update"), output_fields=("envelopeId", "status")
        ),
    )

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        if operation == "create":
            _validate_create(record)
        else:
            _validate_void(record)

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str | None = None,
    ) -> str:
        # Voiding is terminal: the envelope ID is its whole version.
        if operation == "update":
            return f"{target_key}:{record.get('envelopeId', '')}:void"
        return target_key

    def account_identity(self, context: WriteContext) -> str:
        try:
            base, account_id, _ = _client(context).authorization()
        except DocuSignError as exc:
            raise exc.write_error() from exc
        return f"{base}#{account_id}"

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        client = _client(context)
        action = write_action(self.connector_type, record_type, operation)
        try:
            if operation == "update":
                client.void_envelope(record["envelopeId"], record["voidedReason"], action)
                return {"envelopeId": record["envelopeId"], "status": "voided"}
            sent = client.find_sent(request_id, action)
            if sent is None:
                sent = client.send_envelope(envelope_body(record, request_id), action)
        except DocuSignError as exc:
            raise exc.write_error() from exc
        return {
            "envelopeId": str(sent["envelopeId"]),
            "status": str(sent.get("status") or record.get("status", "sent")),
            **({"statusDateTime": sent["statusDateTime"]} if sent.get("statusDateTime") else {}),
        }


register_writer(DocuSignWriter())
