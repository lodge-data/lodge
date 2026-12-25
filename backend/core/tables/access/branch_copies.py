"""Bind an exact canonical physical fork to its current source classification."""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import get_access_principal
from backend.core.tables.access.row_provenance import (
    ROW_PROVENANCE_COLUMN,
    canonical,
    data_payload,
    decode_provenance,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile
from backend.modules.object_storage.transaction_allocations import ObjectAllocation
from backend.workers.access_context import require_system_access


class BranchCopyUnavailable(PermissionError):
    """The pinned source, written bytes or current classification no longer match."""


def _call(session: Session, source: DataTable, destination: DataTable, claims, body):
    principal = get_access_principal()
    if principal is None:
        require_system_access()
    encoded = canonical(body)
    payload, signature = sign_auth_assertion(
        "lodge-db:table-branch-copy",
        {
            "project": str(source.project_id),
            "tenant": str(source.tenant_id) if source.tenant_id else None,
            "source": str(source.id),
            "destination": str(destination.id),
            "branch": str(destination.project_branch_id),
            "actor": principal.principal_id if principal else None,
            "principal_kind": principal.kind if principal else None,
            "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
            "body_sha256": hashlib.sha256(encoded.encode()).hexdigest(),
            **claims,
        },
    )
    try:
        return session.scalar(
            text("SELECT lodge_attest_table_branch_copy(:p,:s,:b)"),
            {"p": payload, "s": signature, "b": encoded},
        )
    except DBAPIError as error:
        code = getattr(error.orig, "pgcode", None)
        reason = code if isinstance(code, str) and len(code) == 5 and code.isalnum() else "database"
        raise BranchCopyUnavailable(f"Branch copy changed or is unavailable ({reason})") from None


def begin_branch_copy(session: Session, source: DataTable, destination: DataTable):
    return _call(session, source, destination, {"operation": "begin"}, {"rows": []})


def publish_branch_copy(
    session: Session,
    source: DataTable,
    destination: DataTable,
    pinned: Mapping[str, Any],
    allocation: ObjectAllocation,
    *,
    head: uuid.UUID,
    files: Sequence[DataTableFile],
    artifacts: Sequence[Mapping[str, Any]],
    parquet_key: str,
    snapshot: int | None,
) -> None:
    from backend.core.tables.transactions.copy_publication import snapshot_publication_body

    principal = get_access_principal()
    body = snapshot_publication_body(
        session,
        destination,
        transaction_id=head,
        files=files,
        artifacts=artifacts,
        row_count=source.row_count,
        parquet_key=parquet_key,
        iceberg_snapshot_id=snapshot,
        committed_by=uuid.UUID(principal.principal_id)
        if principal is not None and principal.kind == "user"
        else None,
        idempotency_key=f"branch-copy:{destination.id}",
        message="Branched table snapshot",
    )
    _call(
        session,
        source,
        destination,
        {"operation": "publish", **pinned, "allocation": str(allocation.id)},
        json.loads(body),
    )
    session.refresh(destination)


def _row(row: Mapping[str, Any]) -> dict[str, Any]:
    data = data_payload(row)
    sources, mac = (
        decode_provenance(row[ROW_PROVENANCE_COLUMN])
        if ROW_PROVENANCE_COLUMN in row
        else ({}, None)
    )
    return {
        "data": data,
        "fields": [
            [name, base64.b64encode(canonical(value).encode()).decode("ascii")]
            for name, value in json.loads(data)[1]
        ],
        "sources": sources,
        "mac": mac,
        "tuple": str(row["__lodge_access_tuple"]) if row.get("__lodge_access_tuple") else None,
    }


def finish_branch_copy(
    session: Session,
    source: DataTable,
    destination: DataTable,
    pinned: Mapping[str, Any],
    original: Any,
    copied: Any,
    allocation: ObjectAllocation,
    artifacts: Sequence[Mapping[str, Any]],
) -> None:
    if original.num_rows != copied.num_rows or set(original.column_names) != set(
        copied.column_names
    ):
        raise PermissionError("Branch copy changed its complete source population")
    if "__row_id" in original.column_names:
        original = original.sort_by([("__row_id", "ascending")])
        copied = copied.sort_by([("__row_id", "ascending")])
    for offset in range(0, original.num_rows + 1, 1024):
        size = min(1024, original.num_rows - offset)
        # Include a final empty checkpoint when the population is a multiple of
        # the batch size; every other final batch carries its actual rows.
        final = offset + size == original.num_rows
        rows = [
            {"source": _row(before), "destination": _row(after)}
            for before, after in zip(
                original.slice(offset, size).to_pylist(),
                copied.slice(offset, size).to_pylist(),
                strict=True,
            )
        ]
        _call(
            session,
            source,
            destination,
            {
                "operation": "rows",
                **pinned,
                "offset": offset,
                "final": final,
                "allocation": str(allocation.id),
                "physical_columns": original.column_names,
                "destination_head": str(destination.live_transaction_id),
            },
            {"rows": rows, "artifacts": list(artifacts) if final else []},
        )
        if final:
            break
