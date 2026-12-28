"""Provider writers: the one contract every two-way connector implements.

A writer turns one reviewed record into one provider write. The object-action
adapter (``connector_write``) and the pipeline writeback node of the same name
are provider-neutral and reach a provider only through this registry, so a new
two-way connector adds a writer here and nothing else in the execution paths.

Every write goes through :func:`write_record`, which makes it replay-safe: the
request is recorded in ``connector_writeback_receipts`` before the provider
call, the provider receives the receipt id as its idempotency key, and a
repeated request returns the stored response instead of writing twice.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, replace
from typing import Any, Callable, Protocol

from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt


class ConnectorWriteError(RuntimeError):
    """A provider write failed; ``diagnostics`` is stored on the receipt."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        response: Any = None,
        provider_details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response = response
        # Provider support references (request ids, trace ids) kept verbatim.
        self.provider_details = dict(provider_details or {})

    def diagnostics(self) -> dict[str, Any]:
        return {
            "message": str(self),
            "status_code": self.status_code,
            "response": self.response,
            **self.provider_details,
        }


class ConnectorWriteCancelled(RuntimeError):
    """The write was cancelled or lost authority before the provider call."""


@dataclass(frozen=True)
class WriteField:
    """One provider field an author can fill from action inputs.

    ``label`` is the plain name shown to authors (default: the field name).
    ``operations`` lists where the field applies (empty: every operation of
    the record type); ``required_for`` names the operations that cannot run
    without it. ``kind`` is ``text`` (one value), ``list`` (one value per
    line), or ``mapping`` (one ``name = value`` pair per line).
    """

    name: str
    description: str
    required_for: tuple[str, ...] = ()
    kind: str = "text"
    operations: tuple[str, ...] = ()
    label: str = ""

    def applies_to(self, operation: str) -> bool:
        return not self.operations or operation in self.operations

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label or self.name.replace("_", " ").capitalize(),
            "description": self.description,
            "required_for": list(self.required_for),
            "kind": self.kind,
            "operations": list(self.operations),
        }


@dataclass(frozen=True)
class WriteRecordType:
    """One writable provider record type and what a write returns.

    ``fields`` is empty for providers whose records are arbitrary objects
    (QuickBooks); the action then takes the whole record as an object input.
    ``oauth_scopes`` are provider scopes a connection must have been granted;
    one signed in before they were requested is asked to sign in again, with
    ``reconnect_reason`` as the plain-language explanation.
    """

    name: str
    operations: tuple[str, ...]
    output_fields: tuple[str, ...]
    #: Plain words for each operation where "Create <name>" would be jargon,
    #: shown wherever someone grants or reviews the permission.
    action_labels: tuple[tuple[str, str], ...] = ()
    label: str = ""
    fields: tuple[WriteField, ...] = ()
    oauth_scopes: tuple[str, ...] = ()
    reconnect_reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label or self.name,
            "operations": list(self.operations),
            "output_fields": list(self.output_fields),
            "action_labels": dict(self.action_labels),
            "fields": [field.as_dict() for field in self.fields],
        }


@dataclass(frozen=True)
class WriteContext:
    """Where a write runs and who it runs as."""

    session_factory: Callable[[], Session]
    connector_id: uuid.UUID
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    actor_id: uuid.UUID | str | None
    background: bool
    # Re-checked immediately before the provider call; raises to stop it.
    before_write: Callable[[], None] | None = None
    # A check still running beside the write; waits for it and raises what it raised.
    # A writer that reads the source first settles it before using what it read.
    settle: Callable[[], None] | None = None
    # The receipt lookup must authorize the same operation as a fresh dispatch.
    action: str = "read"


class ConnectorWriter(Protocol):
    """The contract every provider writer implements.

    A writer whose provider gives markup meaning (Slack's ``<!channel>``) may
    also define ``escape_input(value: str) -> str``. Values that action inputs
    place into a record template pass through it, so object data is shown as
    text and never acts as provider markup; the author's own template text is
    left as written.
    """

    connector_type: str

    @property
    def record_types(self) -> tuple[WriteRecordType, ...]:
        """The immutable record definitions exposed by this writer."""

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        """Raise ``ConnectorWriteError`` when the record cannot be written as given."""

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str,
    ) -> str:
        """The stable key that makes a repeated write of this record a no-op.

        ``target_key`` identifies the Lodge object or source record written;
        ``request_key`` identifies this one request (operation run, pipeline
        effect, notification). Append-style records, where every request is a
        new provider record, key on ``request_key``.
        """

    def account_identity(self, context: WriteContext) -> str:
        """The remote account the connection writes to (receipts are scoped by it)."""

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        """Perform the provider write; return the provider's confirmed record."""


def record_digest(value: Any) -> str:
    """Stable content hash of a JSON record (receipt fingerprints and update keys)."""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()


class PreviewingWriter(Protocol):
    """A writer whose approval screen must state what a write will cost or change."""

    def preview(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        """Plain facts about this write (counts, credits, limits), or a refusal.

        Raises ``ConnectorWriteError`` when the write would be refused at send time,
        so a reviewer never approves something that cannot run.
        """


_WRITERS: dict[str, ConnectorWriter] = {}


def register_writer(writer: ConnectorWriter) -> ConnectorWriter:
    if writer.connector_type in _WRITERS:
        raise RuntimeError(f"writer for {writer.connector_type!r} is already registered")
    if not writer.record_types:
        raise RuntimeError(f"writer for {writer.connector_type!r} declares no record types")
    _WRITERS[writer.connector_type] = writer
    return writer


def _load_writers() -> None:
    # Imported for registration side effects; one line per provider writer.
    import backend.core.connectors.providers.airtable_writeback  # noqa: F401
    import backend.core.connectors.providers.asana.writeback  # noqa: F401
    import backend.core.connectors.providers.collaboration_writeback  # noqa: F401
    import backend.core.connectors.providers.contact_writeback  # noqa: F401
    import backend.core.connectors.providers.document_database_writeback  # noqa: F401
    import backend.core.connectors.providers.docusign.writeback  # noqa: F401
    import backend.core.connectors.providers.dropbox_sign.writeback  # noqa: F401
    import backend.core.connectors.providers.erpnext_writeback  # noqa: F401
    import backend.core.connectors.providers.google_calendar.writeback  # noqa: F401
    import backend.core.connectors.providers.google_directory_writeback  # noqa: F401
    import backend.core.connectors.providers.google_drive.sheets_writeback  # noqa: F401
    import backend.core.connectors.providers.hubspot.writeback  # noqa: F401
    import backend.core.connectors.providers.manufacturing_writeback  # noqa: F401
    import backend.core.connectors.providers.meta_ads.writeback  # noqa: F401
    import backend.core.connectors.providers.netsuite_writeback  # noqa: F401
    import backend.core.connectors.providers.object_writeback  # noqa: F401
    import backend.core.connectors.providers.oracle_fusion_writeback  # noqa: F401
    import backend.core.connectors.providers.publication_writeback  # noqa: F401
    import backend.core.connectors.providers.quickbooks.writeback  # noqa: F401
    import backend.core.connectors.providers.quo.writeback  # noqa: F401
    import backend.core.connectors.providers.salesloft.writeback  # noqa: F401
    import backend.core.connectors.providers.sap_writeback  # noqa: F401
    import backend.core.connectors.providers.service_record_writeback  # noqa: F401
    import backend.core.connectors.providers.slack.writeback  # noqa: F401
    import backend.core.connectors.providers.twilio.writeback  # noqa: F401
    import backend.core.connectors.providers.warehouse_writeback  # noqa: F401
    import backend.core.connectors.providers.whatsapp.writeback  # noqa: F401
    import backend.core.connectors.providers.wix.writeback  # noqa: F401
    import backend.core.connectors.providers.workday_writeback  # noqa: F401
    import backend.core.connectors.providers.zoominfo.writeback  # noqa: F401


def get_writer(connector_type: str) -> ConnectorWriter:
    _load_writers()
    writer = _WRITERS.get(connector_type)
    if writer is None:
        raise ConnectorWriteError(f"{connector_type!r} connections cannot write records.")
    return writer


def write_target(
    connector_type: str, record_type_name: str, operation: str
) -> tuple[ConnectorWriter, WriteRecordType]:
    """The writer and record type for a configured write, or a clear refusal."""
    writer = get_writer(connector_type)
    return writer, _supported_kind(writer, record_type_name, operation)


def _supported_kind(
    writer: ConnectorWriter, record_type_name: str, operation: str
) -> WriteRecordType:
    kind = record_type(writer, record_type_name)
    if operation not in kind.operations:
        raise ConnectorWriteError(
            f"{writer.connector_type} {kind.name} supports {', '.join(kind.operations)}, "
            f"not {operation!r}."
        )
    return kind


def project_connection(
    session: Session,
    *,
    connector_id: Any,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    connector_type: str,
) -> Any:
    """The connection a write may use: same project, tenant, and app, else a refusal."""
    from backend.models.connectors.configs import ConnectorConfig

    try:
        connector = session.get(ConnectorConfig, uuid.UUID(str(connector_id)))
    except ValueError as exc:
        raise ConnectorWriteError("Choose a valid connection.") from exc
    if (
        connector is None
        or connector.project_id != project_id
        or connector.tenant_id != tenant_id
        or connector.connector_type != connector_type
    ):
        raise ConnectorWriteError(
            f"The {connector_type} connection is unavailable in this project."
        )
    return connector


def write_record_types(connector_type: str) -> tuple[WriteRecordType, ...]:
    """What a connector type can write; empty for a read-only connector."""
    _load_writers()
    writer = _WRITERS.get(connector_type)
    return writer.record_types if writer is not None else ()


def record_type(writer: ConnectorWriter, name: str) -> WriteRecordType:
    for candidate in writer.record_types:
        if candidate.name == name:
            return candidate
    raise ConnectorWriteError(f"{writer.connector_type} cannot write {name!r} records.")


def write_action(connector_type: str, record_type_name: str, operation: str) -> str:
    """The grant action a connection must allow for this write."""
    return f"{connector_type}.{record_type_name}.{operation}"


def write_actions(connector_type: str) -> list[str]:
    """Every grantable write action for a connector type, empty when it cannot write."""
    return [
        write_action(connector_type, kind.name, operation)
        for kind in sorted(write_record_types(connector_type), key=lambda item: item.name)
        for operation in kind.operations
    ]


def validate_write(
    writer: ConnectorWriter, record_type_name: str, operation: str, record: Any
) -> None:
    _supported_kind(writer, record_type_name, operation)
    if not isinstance(record, dict) or not record:
        raise ConnectorWriteError("A provider write requires a nonempty record object.")
    writer.validate(record_type_name, operation, record)


def write_preview(
    writer: ConnectorWriter,
    context: WriteContext,
    *,
    record_type: str,
    operation: str,
    record: Any,
) -> dict[str, Any] | None:
    """The writer's statement of what this write will do, or ``None`` if it gives none."""
    validate_write(writer, record_type, operation, record)
    preview = getattr(writer, "preview", None)
    if preview is None:
        return None
    return preview(context, record_type=record_type, operation=operation, record=record)


def write_record(
    writer: ConnectorWriter,
    context: WriteContext,
    *,
    record_type: str,
    operation: str,
    record: dict[str, Any],
    key: str,
) -> dict[str, Any]:
    """Write once per (account, record type, operation, key); replays return the receipt."""
    if not isinstance(key, str) or not key.strip():
        raise ConnectorWriteError("A provider write requires a stable record key.")
    validate_write(writer, record_type, operation, record)
    request = {"record_type": record_type, "operation": operation, "record": record}
    fingerprint = record_digest(request)
    context = replace(context, action=write_action(writer.connector_type, record_type, operation))
    account = writer.account_identity(context)
    receipt_id = uuid.uuid5(context.project_id, f"{account}:{record_type}:{operation}:{key}")
    with selected_branch_scope(None), context.session_factory() as session:
        session.execute(
            insert(ConnectorWritebackReceipt)
            .values(
                id=receipt_id,
                tenant_id=context.tenant_id,
                project_id=context.project_id,
                connector_id=context.connector_id,
                request_key=key,
                request_hash=fingerprint,
                request=request,
            )
            .on_conflict_do_nothing(index_elements=["id"])
        )
        session.commit()
    with selected_branch_scope(None), context.session_factory() as session:
        receipt = session.exec(
            select(ConnectorWritebackReceipt)
            .where(
                ConnectorWritebackReceipt.id == receipt_id,
                ConnectorWritebackReceipt.tenant_id == context.tenant_id,
                ConnectorWritebackReceipt.project_id == context.project_id,
            )
            .with_for_update()
        ).one()
        if receipt.request_hash != fingerprint:
            raise ConnectorWriteError(
                "This record key was already written with different data; "
                "review the existing write."
            )
        if receipt.response is not None:
            return receipt.response
        # Some providers have no idempotency key. Persist the dispatch intent
        # before their call so a crash or timeout cannot silently repeat it.
        fenced = getattr(writer, "requires_dispatch_fence", False) is True
        if fenced:
            if (receipt.last_failure or {}).get("dispatch_uncertain"):
                raise ConnectorWriteError(
                    "The previous write may have reached the provider. Check the provider "
                    "before starting a new write; this request will not be sent again."
                )
            receipt.last_failure = {"dispatch_uncertain": True}
            session.add(receipt)
            session.commit()
            receipt = session.exec(
                select(ConnectorWritebackReceipt)
                .where(
                    ConnectorWritebackReceipt.id == receipt_id,
                    ConnectorWritebackReceipt.tenant_id == context.tenant_id,
                    ConnectorWritebackReceipt.project_id == context.project_id,
                )
                .with_for_update()
            ).one()
        try:
            response = writer.write(
                context,
                record_type=record_type,
                operation=operation,
                record=record,
                request_id=str(receipt_id),
            )
        except ConnectorWriteError as exc:
            failure = exc.diagnostics()
            if fenced:
                failure["dispatch_uncertain"] = not exc.provider_details.get(
                    "definitely_not_sent", False
                )
            receipt.last_failure = failure
            session.add(receipt)
            session.commit()
            raise
        except ConnectorWriteCancelled:
            if fenced:
                receipt.last_failure = None
                session.add(receipt)
                session.commit()
            raise
        receipt.response = response
        receipt.last_failure = None
        session.add(receipt)
        session.commit()
        return response


__all__ = [
    "ConnectorWriteCancelled",
    "ConnectorWriteError",
    "ConnectorWriter",
    "PreviewingWriter",
    "WriteContext",
    "WriteField",
    "WriteRecordType",
    "get_writer",
    "project_connection",
    "record_digest",
    "record_type",
    "register_writer",
    "validate_write",
    "write_action",
    "write_actions",
    "write_preview",
    "write_record",
    "write_record_types",
    "write_target",
]
