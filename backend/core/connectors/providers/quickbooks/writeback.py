"""QuickBooks Online as a registered connector writer."""

from __future__ import annotations

from typing import Any

from backend.core.connectors.providers.quickbooks.client import (
    WRITE_ENTITIES,
    QuickBooksClient,
    QuickBooksError,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteRecordType,
    register_writer,
)


def _client(context: WriteContext) -> QuickBooksClient:
    return QuickBooksClient(
        session_factory=context.session_factory,
        connector_id=context.connector_id,
        project_id=context.project_id,
        tenant_id=context.tenant_id,
        before_write=context.before_write,
        actor_id=context.actor_id,
        background=context.background,
    )


def _write_error(exc: QuickBooksError) -> ConnectorWriteError:
    return ConnectorWriteError(
        str(exc),
        status_code=exc.status_code,
        response=exc.response,
        provider_details={"intuit_tid": exc.intuit_tid},
    )


class QuickBooksWriter:
    connector_type = "quickbooks"
    record_types = tuple(
        WriteRecordType(
            name=entity, operations=("create", "update"), output_fields=("Id", "SyncToken")
        )
        for entity in WRITE_ENTITIES
    )

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        try:
            QuickBooksClient.validate_write(record_type, operation, record)
        except QuickBooksError as exc:
            raise _write_error(exc) from exc

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str,
    ) -> str:
        # An update is keyed by the SyncToken it was reviewed against, so the
        # next reviewed update of the same record is a new write, not a replay.
        # A create is keyed by the Lodge record, so one record is one entity.
        if operation == "update":
            return f"{target_key}:{record.get('SyncToken', '')}"
        return target_key

    def account_identity(self, context: WriteContext) -> str:
        try:
            company_url, _ = _client(context)._authorization()
        except QuickBooksError as exc:
            raise _write_error(exc) from exc
        return company_url

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        try:
            return _client(context).write(record_type, operation, record, request_id)
        except QuickBooksError as exc:
            raise _write_error(exc) from exc


register_writer(QuickBooksWriter())
