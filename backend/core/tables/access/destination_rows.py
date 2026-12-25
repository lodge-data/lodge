"""Mint destination-bound row evidence after reading exact authenticated source rows."""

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

from backend.core.auth.base import AuthUser
from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.auth.project_access import verify_project_access
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.policies.project_policy import ProjectPolicyOperation, enforce_project_policy
from backend.core.tables.access.row_provenance import (
    ROW_PROVENANCE_COLUMN,
    canonical,
    data_payload,
    decode_provenance,
    signing_payload,
)
from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ACCESS_TUPLE_COLUMN,
    INTERNAL_ROW_ID_COLUMN,
)
from backend.core.tables.transactions.common import _assert_datatable_write_scope
from backend.models.tables.data_tables import DataTable


class TableDestinationUnavailable(PermissionError):
    """The selected data or destination is no longer available to this copy."""


def selection_head(
    session: Session, table: DataTable, columns: Sequence[str], *, operation: str = "read"
) -> dict[str, Any]:
    """Digest the exact current immutable file/snapshot manifest after admission."""
    return session.scalar(
        text("SELECT lodge_table_selection_head(:p,:t,:op,CAST(:columns AS text[]))"),
        {"p": table.project_id, "t": table.id, "op": operation, "columns": list(columns)},
    )


def prepare_destination_rows(
    session: Session,
    source: DataTable,
    destination: DataTable,
    user: AuthUser,
    rows: Sequence[Mapping[str, Any]],
    columns: Sequence[str],
    *,
    selection: Mapping[str, str],
) -> list[dict[str, Any]]:
    """Copy selected values and retain every source operation requirement.

    ``rows`` must come directly from the canonical physical reader, including
    its complete authentication columns. Never pass request-supplied rows.
    This signs a fresh, empty same-project destination; ordinary writer authority
    and publication still belong to the transaction writer.
    """
    principal = get_access_principal()
    if (
        principal is None
        or (principal.kind, principal.principal_id) != (user.principal_kind, user.user_id)
        or source.project_id != destination.project_id
    ):
        raise PermissionError("Table copy requires its current same-project viewer")
    verify_project_access(session, source.project_id, user, capability="asset.read.content")
    verify_project_access(session, destination.project_id, user, capability="asset.write.content")
    enforce_project_policy(
        session,
        project_id=destination.project_id,
        actor=user,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    _assert_datatable_write_scope(destination)
    logical = uuid.UUID(selection["logical_id"])
    copied = []
    evidence = []
    for row in rows:
        sources, mac = decode_provenance(row.get(ROW_PROVENANCE_COLUMN))
        selected = {name: row[name] for name in columns}
        if INTERNAL_ROW_ID_COLUMN in row:
            selected[INTERNAL_ROW_ID_COLUMN] = row[INTERNAL_ROW_ID_COLUMN]
        copied.append(selected)
        evidence.append(
            {
                "source_data": data_payload(row),
                "source_fields": [
                    [name, base64.b64encode(canonical(value).encode()).decode("ascii")]
                    for name, value in json.loads(data_payload(row))[1]
                ],
                "source_payload": signing_payload(source.project_id, logical, row, sources),
                "source_mac": mac,
                "destination_data": data_payload(selected),
            }
        )
    encoded = canonical(evidence)
    payload, signature = sign_auth_assertion(
        "lodge-db:table-destination-rows",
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
            "operation": "export",
            "rows_sha256": hashlib.sha256(encoded.encode()).hexdigest(),
            "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
        },
    )
    try:
        stamps = session.scalar(
            text("SELECT lodge_sign_table_destination_rows(:payload,:signature,:rows)"),
            {"payload": payload, "signature": signature, "rows": encoded},
        )
    except DBAPIError as error:
        # SQLAlchemy's error text includes bound row data. A persisted job's
        # operator-visible failure must never contain those selected values.
        code = getattr(error.orig, "pgcode", None)
        reason = code if isinstance(code, str) and len(code) == 5 and code.isalnum() else "database"
        raise TableDestinationUnavailable(f"Table copy admission failed ({reason})") from None
    if len(stamps) != len(copied):
        raise PermissionError("Table destination evidence is incomplete")
    for row, stamp in zip(copied, stamps, strict=True):
        row[ROW_PROVENANCE_COLUMN] = stamp["provenance"]
        row[INTERNAL_ACCESS_TUPLE_COLUMN] = stamp["tuple"]
    return copied
