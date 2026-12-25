"""Dropbox Sign signature requests as a registered connector writer.

Create sends a request from one or more templates with the reviewed signer
roles and custom field values. Update cancels an incomplete request; Dropbox
Sign does not let an integration edit a sent request's documents or signers.
"""

from __future__ import annotations

from typing import Any

from backend.core.connectors.providers.dropbox_sign.client import (
    REQUEST_MARKER,
    DropboxSignClient,
    DropboxSignError,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteRecordType,
    register_writer,
    write_action,
)

CREATE_FIELDS = frozenset(
    {
        "template_ids",
        "signers",
        "ccs",
        "custom_fields",
        "title",
        "subject",
        "message",
        "signing_redirect_url",
        "signing_options",
        "metadata",
    }
)
UPDATE_FIELDS = frozenset({"signature_request_id"})


def _client(context: WriteContext) -> DropboxSignClient:
    return DropboxSignClient(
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


def _validate_create(record: dict[str, Any]) -> None:
    if "test_mode" in record:
        raise ConnectorWriteError("Test mode is a connection setting, not a record field.")
    unknown = set(record) - CREATE_FIELDS
    if unknown:
        raise ConnectorWriteError(
            f"Unsupported signature request fields: {', '.join(sorted(unknown))}."
        )
    templates = record.get("template_ids")
    if not isinstance(templates, list) or not templates or not all(map(_text, templates)):
        raise ConnectorWriteError("Choose at least one Dropbox Sign template (template_ids).")
    signers = record.get("signers")
    if (
        not isinstance(signers, list)
        or not signers
        or any(
            not isinstance(signer, dict)
            or not all(_text(signer.get(key)) for key in ("role", "name", "email_address"))
            for signer in signers
        )
    ):
        raise ConnectorWriteError("Each signer needs a role, name, and email_address.")
    fields = record.get("custom_fields", [])
    if not isinstance(fields, list) or any(
        not isinstance(field, dict) or not _text(field.get("name")) for field in fields
    ):
        raise ConnectorWriteError("custom_fields must be a list of named values.")
    metadata = record.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ConnectorWriteError("metadata must be an object.")
    if REQUEST_MARKER in metadata:
        raise ConnectorWriteError(f"{REQUEST_MARKER} is reserved for Lodge delivery tracking.")
    if len(metadata) >= 10:
        raise ConnectorWriteError(
            "Dropbox Sign allows 10 metadata keys and Lodge reserves one; use at most 9."
        )


def _validate_cancel(record: dict[str, Any]) -> None:
    if set(record) - UPDATE_FIELDS or not _text(record.get("signature_request_id")):
        raise ConnectorWriteError("Cancelling a request takes only its signature_request_id.")


def request_body(record: dict[str, Any], request_id: str, *, test_mode: bool) -> dict[str, Any]:
    return {
        **record,
        "metadata": {**(record.get("metadata") or {}), REQUEST_MARKER: request_id},
        "test_mode": test_mode,
    }


class DropboxSignWriter:
    connector_type = "dropbox_sign"
    record_types: tuple[WriteRecordType, ...] = (
        WriteRecordType(
            name="SignatureRequest",
            operations=("create", "update"),
            output_fields=("signature_request_id", "status"),
        ),
    )

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        if operation == "create":
            _validate_create(record)
        else:
            _validate_cancel(record)

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str | None = None,
    ) -> str:
        # Cancelling is terminal: the request ID is its whole version.
        if operation == "update":
            return f"{target_key}:{record.get('signature_request_id', '')}:cancel"
        return target_key

    def account_identity(self, context: WriteContext) -> str:
        try:
            return _client(context).account_id()
        except DropboxSignError as exc:
            raise exc.write_error() from exc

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
                client.cancel(record["signature_request_id"], action)
                return {
                    "signature_request_id": record["signature_request_id"],
                    "status": "canceled",
                }
            _, config = client.authorization(action)
            sent = client.find_sent(request_id, action)
            if sent is None:
                sent = client.send_with_template(
                    request_body(record, request_id, test_mode=config.get("test_mode") is True),
                    action,
                )
        except DropboxSignError as exc:
            raise exc.write_error() from exc
        return {
            "signature_request_id": str(sent["signature_request_id"]),
            "status": "complete" if sent.get("is_complete") else "awaiting_signature",
            "test_mode": bool(sent.get("test_mode")),
        }


register_writer(DropboxSignWriter())
