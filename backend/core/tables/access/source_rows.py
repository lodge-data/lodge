"""Authenticate legacy rows obtained from the actual pinned physical reader."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import AccessPrincipal, get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.tables.access.row_provenance import (
    ROW_PROVENANCE_COLUMN,
    InvalidRowProvenance,
    canonical,
    data_payload,
)
from backend.core.tables.ingestion.column_schema import INTERNAL_ACCESS_TUPLE_COLUMN
from backend.models.tables.data_tables import DataTable


def attest_legacy_source_rows(
    session: Session,
    table: DataTable,
    rows: Sequence[Mapping[str, Any]],
    *,
    head: Mapping[str, Any],
    physical_columns: Sequence[str],
    selected_columns: Sequence[str],
    operation: str,
) -> list[dict[str, Any]]:
    """Internal physical-reader boundary; never accepts client-supplied rows."""
    principal = get_access_principal()
    if principal is None or ROW_PROVENANCE_COLUMN in physical_columns:
        raise InvalidRowProvenance("Legacy source evidence is unavailable")
    result: list[dict[str, Any]] = []
    for batch, body in _encoded_batches(rows):
        stamps = _attest_batch(
            session,
            table,
            body,
            head=head,
            physical_columns=physical_columns,
            selected_columns=selected_columns,
            operation=operation,
            principal=principal,
        )
        if len(stamps) != len(batch):
            raise InvalidRowProvenance("Complete legacy row evidence is required")
        result.extend(
            dict(row, **{ROW_PROVENANCE_COLUMN: stamp})
            for row, stamp in zip(batch, stamps, strict=True)
        )
    return result


# Bound the encoded SQL input, which repeats canonical values as base64 fields.
# A single larger row is admitted intact in its own batch; values are never cut.
_MAX_BATCH_BYTES = 1024 * 1024
_MAX_BATCH_ROWS = 128


def _encoded_batches(
    rows: Sequence[Mapping[str, Any]],
) -> Iterator[tuple[list[Mapping[str, Any]], str]]:
    batch: list[Mapping[str, Any]] = []
    encoded: list[str] = []
    size = 2
    for row in rows:
        data = data_payload(row)
        item = canonical(
            {
                "data": data,
                "fields": [
                    [name, base64.b64encode(canonical(value).encode()).decode("ascii")]
                    for name, value in json.loads(data)[1]
                ],
                "tuple": str(row[INTERNAL_ACCESS_TUPLE_COLUMN])
                if row.get(INTERNAL_ACCESS_TUPLE_COLUMN) is not None
                else None,
            }
        )
        item_size = len(item.encode("utf-8"))
        if batch and (len(batch) >= _MAX_BATCH_ROWS or size + 1 + item_size > _MAX_BATCH_BYTES):
            yield batch, "[" + ",".join(encoded) + "]"
            batch, encoded, size = [], [], 2
        size += item_size + bool(batch)
        batch.append(row)
        encoded.append(item)
    if batch or not rows:
        yield batch, "[" + ",".join(encoded) + "]"


def _attest_batch(
    session: Session,
    table: DataTable,
    body: str,
    *,
    head: Mapping[str, Any],
    physical_columns: Sequence[str],
    selected_columns: Sequence[str],
    operation: str,
    principal: AccessPrincipal,
) -> list[str]:
    payload, signature = sign_auth_assertion(
        "lodge-db:table-source-rows",
        {
            "project": str(table.project_id),
            "tenant": str(get_tenant_id()) if get_tenant_id() else None,
            "actor": principal.principal_id,
            "principal_kind": principal.kind,
            "source": str(table.id),
            "head": str(table.live_transaction_id) if table.live_transaction_id else None,
            "manifest": head["manifest"],
            "physical_columns": list(physical_columns),
            "columns": list(selected_columns),
            "operation": operation,
            "rows_sha256": hashlib.sha256(body.encode()).hexdigest(),
            "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
        },
    )
    try:
        stamps = session.scalar(
            text("SELECT lodge_attest_table_source_rows(:payload,:signature,:rows)"),
            {"payload": payload, "signature": signature, "rows": body},
        )
    except DBAPIError as error:
        code = getattr(error.orig, "pgcode", None)
        reason = code if isinstance(code, str) and len(code) == 5 and code.isalnum() else "database"
        raise InvalidRowProvenance(f"Stored source admission failed ({reason})") from None
    return stamps
