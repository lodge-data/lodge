"""DataTable branches CRUD.

Mirrors the QDA workspace-branches endpoint shape so the
version-control sidebar UI ports across with minimal change. Five
endpoints under ``/tables/{table_id}/branches``:

- ``GET``: list branches (default-first, then alphabetical, optionally
  including archived)
- ``POST``: create a new branch starting at the default branch's head
  (or from any specified historical transaction)
- ``PATCH``: rename / update description
- ``DELETE``: archive (default branch is protected; cannot be archived)
- ``POST .../unarchive``: restore an archived branch

Read-path integration (``GET /tables/{id}/rows?branch=...``) lives
elsewhere alongside the checkout flow that moves the head pointer.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.tables.ingestion.branching import visible_table_or_none
from backend.models.tables.branches import (
    DataTableBranch,
    DataTableBranchCreate,
    DataTableBranchRead,
    DataTableBranchUpdate,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction

router = APIRouter(prefix="/tables", tags=["tables"])
logger = logging.getLogger(__name__)


def _table_or_404(session: Session, table_id: uuid.UUID) -> DataTable:
    table = visible_table_or_none(session, table_id)
    if table is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Table not found",
        )
    return table


def _branch_or_404(
    session: Session,
    datatable_id: uuid.UUID,
    branch_id: uuid.UUID,
    *,
    include_archived: bool = False,
) -> DataTableBranch:
    stmt = select(DataTableBranch).where(
        DataTableBranch.id == branch_id,
        DataTableBranch.datatable_id == datatable_id,
    )
    if not include_archived:
        stmt = stmt.where(col(DataTableBranch.archived_at).is_(None))
    branch = session.scalars(stmt).first()
    if branch is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Branch not found",
        )
    return branch


def _transaction_or_404(
    session: Session,
    datatable_id: uuid.UUID,
    transaction_id: uuid.UUID,
) -> DataTableTransaction:
    """Verify a transaction exists AND belongs to this datatable.

    Cross-table branching is rejected — a branch's head must point at
    a commit in its own datatable's history. This also guards against
    a curious caller submitting an arbitrary UUID hoping to coerce a
    cross-tenant link via the ``head_transaction_id`` column.
    """
    txn = session.get(DataTableTransaction, transaction_id)
    if txn is None or txn.datatable_id != datatable_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Source transaction not found in this DataTable",
        )
    return txn


def _serialize_branch(branch: DataTableBranch) -> DataTableBranchRead:
    return DataTableBranchRead.model_validate(branch, from_attributes=True)


@router.get(
    "/{table_id}/branches",
    response_model=list[DataTableBranchRead],
)
def list_table_branches(
    table_id: uuid.UUID,
    include_archived: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[DataTableBranchRead]:
    with get_session() as session:
        table = _table_or_404(session, table_id)
        verify_project_access(session, table.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        stmt = select(DataTableBranch).where(
            DataTableBranch.datatable_id == table_id,
        )
        if not include_archived:
            stmt = stmt.where(col(DataTableBranch.archived_at).is_(None))
        # Default-first, then by name. Stable ordering matters for
        # the sidebar UI.
        rows = session.scalars(
            stmt.order_by(
                col(DataTableBranch.is_default).desc(),
                col(DataTableBranch.name),
                col(DataTableBranch.created_at),
            )
        ).all()
        return [_serialize_branch(b) for b in rows]


@router.post(
    "/{table_id}/branches",
    response_model=DataTableBranchRead,
    status_code=status.HTTP_201_CREATED,
)
def create_table_branch(
    table_id: uuid.UUID,
    body: DataTableBranchCreate,
    user: AuthUser = Depends(get_current_user),
) -> DataTableBranchRead:
    with get_session() as session:
        table = _table_or_404(session, table_id)
        verify_project_access(session, table.project_id, user, capability="asset.read.content")
        verify_project_capability(session, table.project_id, user, "branch.write")
        verify_project_irb_active(
            session,
            table.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )

        if body.from_transaction_id is not None:
            head_txn_id: Optional[uuid.UUID] = _transaction_or_404(
                session, table_id, body.from_transaction_id
            ).id
        else:
            # Branch off main: pick the active default branch's head.
            # Falls back to the table's live_transaction_id if for
            # some reason there is no default branch yet (the 0164
            # migration backfills one for every existing row).
            default_branch = session.scalars(
                select(DataTableBranch)
                .where(DataTableBranch.datatable_id == table_id)
                .where(col(DataTableBranch.is_default).is_(True))
                .where(col(DataTableBranch.archived_at).is_(None))
                .limit(1)
            ).first()
            head_txn_id = (
                default_branch.head_transaction_id
                if default_branch is not None
                else table.live_transaction_id
            )

        branch = DataTableBranch(
            datatable_id=table_id,
            tenant_id=table.tenant_id,
            name=body.name,
            description=body.description,
            head_transaction_id=head_txn_id,
            is_default=False,
            created_by=parse_actor(user),
        )
        session.add(branch)
        try:
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Another branch already uses this name",
            ) from exc
        session.refresh(branch)
        return _serialize_branch(branch)


@router.patch(
    "/{table_id}/branches/{branch_id}",
    response_model=DataTableBranchRead,
)
def update_table_branch(
    table_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: DataTableBranchUpdate,
    user: AuthUser = Depends(get_current_user),
) -> DataTableBranchRead:
    with get_session() as session:
        table = _table_or_404(session, table_id)
        verify_project_access(session, table.project_id, user, capability="asset.read.content")
        verify_project_capability(session, table.project_id, user, "branch.write")
        verify_project_irb_active(
            session,
            table.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        branch = _branch_or_404(session, table_id, branch_id)
        data = body.model_dump(exclude_unset=True)
        if "name" in data:
            branch.name = data["name"]
        if "description" in data:
            branch.description = data["description"]
        session.add(branch)
        try:
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Another branch already uses this name",
            ) from exc
        session.refresh(branch)
        return _serialize_branch(branch)


@router.delete(
    "/{table_id}/branches/{branch_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def archive_table_branch(
    table_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        table = _table_or_404(session, table_id)
        verify_project_access(session, table.project_id, user, capability="asset.read.content")
        verify_project_capability(session, table.project_id, user, "branch.write")
        verify_project_irb_active(
            session,
            table.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        branch = _branch_or_404(session, table_id, branch_id)
        if branch.is_default:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Default branch cannot be archived",
            )
        branch.archived_at = datetime.now(timezone.utc)
        session.add(branch)
        session.commit()


@router.post(
    "/{table_id}/branches/{branch_id}/unarchive",
    response_model=DataTableBranchRead,
)
def unarchive_table_branch(
    table_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> DataTableBranchRead:
    with get_session() as session:
        table = _table_or_404(session, table_id)
        verify_project_access(session, table.project_id, user, capability="asset.read.content")
        verify_project_capability(session, table.project_id, user, "branch.write")
        verify_project_irb_active(
            session,
            table.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        branch = _branch_or_404(session, table_id, branch_id, include_archived=True)
        if branch.archived_at is None:
            return _serialize_branch(branch)
        branch.archived_at = None
        session.add(branch)
        try:
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Another active branch already uses this name",
            ) from exc
        session.refresh(branch)
        return _serialize_branch(branch)
