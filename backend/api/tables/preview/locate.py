"""Resolve a cited source identity to a position in the current table."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.tables.branches.resolver import BranchResolveError, resolve_read_transaction
from backend.core.tables.ingestion.branching import visible_table_or_none
from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN
from backend.core.tables.storage.tiered_read import TieredReadError, open_row_stream
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.tabular_mapping.common import _json_safe_scalar

router = APIRouter()


def source_row_identity(session: Session, table: DataTable, row_key: str) -> dict[str, Any]:
    """Ontology keys hash source identities; raw row IDs are a separate namespace."""
    identities = session.exec(
        select(EntityTabularContribution.identity_values)
        .where(
            col(EntityTabularContribution.datatable_id) == table.id,
            col(EntityTabularContribution.project_id) == table.project_id,
            col(EntityTabularContribution.tenant_id) == table.tenant_id,
            col(EntityTabularContribution.row_key) == row_key,
            # Relationship contributions share the source row key, but their
            # identity values describe an endpoint rather than the input row.
            col(EntityTabularContribution.relationship_key).is_(None),
        )
        .distinct()
        .limit(2)
    ).all()
    if len(identities) > 1:
        raise HTTPException(
            status_code=409, detail="This source reference has conflicting identities."
        )
    if identities:
        identity = identities[0]
        if not isinstance(identity, dict) or not identity:
            raise HTTPException(
                status_code=410, detail="The source identity is no longer available."
            )
        return identity
    return {INTERNAL_ROW_ID_COLUMN: row_key}


def locate_source_row(
    session: Session,
    table: DataTable,
    *,
    row_key: str,
    transaction_id: uuid.UUID | None,
) -> dict[str, Any]:
    identity = source_row_identity(session, table, row_key)
    columns = sorted(identity)
    expected = tuple(identity[name] for name in columns)
    first_row_index = None
    readable_identity: dict[str, Any] = {}
    matching_rows = 0
    offset = 0
    # Use the preview reader's row order and tier rules. Narrow batches avoid
    # decoding the full table just to locate a source identity.
    with open_row_stream(
        session,
        table,
        transaction_id=transaction_id,
        include_internal_columns=True,
    ) as stream:
        if all(column in stream.columns for column in columns):
            assert stream.iter_columns is not None
            for batch in stream.iter_columns(columns):
                for index, values in enumerate(batch):
                    actual = tuple(_json_safe_scalar(value) for value in values)
                    if actual == expected:
                        if first_row_index is None:
                            first_row_index = offset + index
                            readable_identity = dict(zip(columns, actual, strict=True))
                        matching_rows += 1
                offset += len(batch)
        served_transaction = (
            transaction_id or table.live_transaction_id if stream.source == "transaction" else None
        )
    return {
        "first_row_index": first_row_index,
        "matching_rows": matching_rows,
        "identity": readable_identity,
        "transaction_id": str(served_transaction) if served_transaction else None,
    }


@router.get("/{table_id}/source-row")
def get_table_source_row(
    table_id: uuid.UUID,
    row_key: str = Query(min_length=1, max_length=512),
    branch: uuid.UUID | None = Query(default=None),
    as_of_transaction: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_session() as session:
        table = visible_table_or_none(session, table_id)
        if table is None or table.archived_at is not None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, table.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            transaction_id = resolve_read_transaction(
                session,
                datatable_id=table.id,
                branch_id=branch,
                transaction_id=as_of_transaction,
            )
        except BranchResolveError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        try:
            return locate_source_row(session, table, row_key=row_key, transaction_id=transaction_id)
        except TieredReadError as exc:
            raise HTTPException(
                status_code=410, detail="The source row could not be located."
            ) from exc
