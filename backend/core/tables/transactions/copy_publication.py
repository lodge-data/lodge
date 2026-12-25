"""Publish a complete fresh copy with an exact source-bound database receipt."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.auth.project_access import verify_project_access
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.policies.project_policy import ProjectPolicyOperation, enforce_project_policy
from backend.core.tables.access.destination_rows import TableDestinationUnavailable
from backend.core.tables.transactions.common import (
    _assert_datatable_write_scope,
    _publish_live_datatable_materialized,
)
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile, DataTableStats
from backend.models.tables.transactions import DataTableTransaction


def _database_values(model: Any) -> dict[str, Any]:
    """Use database column names, including complete model defaults."""
    return {
        attribute.columns[0].name: getattr(model, attribute.key)
        for attribute in inspect(type(model)).column_attrs
    }


def snapshot_publication_body(
    session: Session,
    destination: DataTable,
    *,
    transaction_id: uuid.UUID,
    files: Sequence[DataTableFile],
    artifacts: Sequence[Mapping[str, Any]],
    row_count: int,
    parquet_key: str,
    iceberg_snapshot_id: int | None = None,
    committed_by: uuid.UUID | None = None,
    idempotency_key: str,
    message: str,
) -> str:
    """Describe exact rows before the fixed publisher admits and writes them."""
    before = session.scalar(
        text("SELECT to_jsonb(t) FROM data_tables t WHERE id=:id"), {"id": destination.id}
    )
    after = {**before, "live_transaction_id": str(transaction_id), "row_count": row_count}
    transaction = DataTableTransaction(
        id=transaction_id,
        tenant_id=destination.tenant_id,
        project_branch_id=destination.project_branch_id,
        datatable_id=destination.id,
        transaction_type="snapshot",
        parquet_object_key=parquet_key,
        row_count=row_count,
        effective_row_count=row_count,
        committed_at=datetime.now(timezone.utc),
        committed_by=committed_by,
        schema_snapshot=destination.columns,
        idempotency_key=idempotency_key,
        message=message,
        iceberg_snapshot_id=iceberg_snapshot_id,
    )
    branch = DataTableBranch(
        tenant_id=destination.tenant_id,
        project_branch_id=destination.project_branch_id,
        datatable_id=destination.id,
        name="main",
        head_transaction_id=transaction_id,
        is_default=True,
        created_by=transaction.committed_by,
    )
    stats = DataTableStats(
        tenant_id=destination.tenant_id,
        project_branch_id=destination.project_branch_id,
        datatable_id=destination.id,
        record_count=row_count,
        next_row_id=row_count,
        active_file_count=len(files),
        total_size_bytes=sum(int(artifact["size"]) for artifact in artifacts),
    )
    return json.dumps(
        {
            "before": before,
            "after": after,
            "transaction": _database_values(transaction),
            "branch": _database_values(branch),
            "stats": _database_values(stats),
            "files": [_database_values(file) for file in files],
            "artifacts": list(artifacts),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def publish_table_copy(
    session: Session,
    source: DataTable,
    destination: DataTable,
    user: AuthUser,
    *,
    selection: Mapping[str, Any],
    columns: Sequence[str],
    transaction_id: uuid.UUID,
    files: Sequence[DataTableFile],
    artifacts: Sequence[Mapping[str, Any]],
    row_count: int,
    parquet_key: str,
    iceberg_snapshot_id: int | None = None,
    allocation_id: uuid.UUID,
) -> None:
    """Caller stages fresh authenticated files, then publishes once without committing."""
    principal = get_access_principal()
    if principal is None or (principal.kind, principal.principal_id) != (
        user.principal_kind,
        user.user_id,
    ):
        raise PermissionError("Table copy requires its current initiating person")
    verify_project_access(session, destination.project_id, user, capability="asset.write.content")
    enforce_project_policy(
        session,
        project_id=destination.project_id,
        actor=user,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    _assert_datatable_write_scope(destination)
    body = snapshot_publication_body(
        session,
        destination,
        transaction_id=transaction_id,
        files=files,
        artifacts=artifacts,
        row_count=row_count,
        parquet_key=parquet_key,
        iceberg_snapshot_id=iceberg_snapshot_id,
        committed_by=uuid.UUID(user.user_id) if user.principal_kind == "user" else None,
        idempotency_key=f"copy:{transaction_id}",
        message="Copied selected table data",
    )
    payload, signature = sign_auth_assertion(
        "lodge-db:table-copy-publication",
        {
            "project": str(source.project_id),
            "tenant": str(get_tenant_id()) if get_tenant_id() else None,
            "actor": principal.principal_id,
            "principal_kind": principal.kind,
            "source": str(source.id),
            "destination": str(destination.id),
            "destination_branch": str(destination.project_branch_id)
            if destination.project_branch_id
            else None,
            "head": str(source.live_transaction_id) if source.live_transaction_id else None,
            "manifest": selection["manifest"],
            "columns": list(columns),
            "body_sha256": hashlib.sha256(body.encode()).hexdigest(),
            "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
            "allocation": str(allocation_id),
        },
    )
    try:
        session.execute(
            text("SELECT lodge_publish_table_copy(:payload,:signature,:body)"),
            {"payload": payload, "signature": signature, "body": body},
        )
    except DBAPIError as error:
        code = getattr(error.orig, "pgcode", None)
        reason = code if isinstance(code, str) and len(code) == 5 and code.isalnum() else "database"
        raise TableDestinationUnavailable(f"Table publication failed ({reason})") from None
    session.refresh(destination)
    stored_transaction = session.get(DataTableTransaction, transaction_id)
    if stored_transaction is None:
        raise RuntimeError("Copied table transaction was not published")
    _publish_live_datatable_materialized(
        session,
        datatable=destination,
        transaction=stored_transaction,
        row_count=row_count,
        columns_count=len(columns),
        materialization_context={"copied_from_table_id": str(source.id)},
    )
