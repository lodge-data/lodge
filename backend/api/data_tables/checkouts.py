"""Per-user branch checkout for a DataTable.

Three endpoints under ``/tables/{table_id}/checkout``:

- ``GET``: return the calling user's effective checkout. When no
  row exists, returns a synthetic record pointing at the default
  branch with ``synthetic=True`` so the UI can render an "implicit
  default" affordance.
- ``PUT``: pin the user to ``branch_id`` (and optionally a non-head
  ``transaction_id`` for time-travel). Upserts on the unique
  ``(datatable_id, user_id)`` constraint.
- ``DELETE``: clear the user's checkout, falling back to the
  default-branch synthetic record on next read.

The agent SQL path consults the calling user's checkouts when
resolving DataTables for a query.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.tables.ingestion.branching import visible_table_or_none
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.checkouts import (
    CHECKOUT_STATUS_CLEAN,
    CHECKOUT_STATUS_DETACHED,
    DataTableCheckout,
    DataTableCheckoutRead,
    DataTableCheckoutSet,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction

router = APIRouter(prefix="/tables", tags=["tables"])
logger = logging.getLogger(__name__)


def _table_or_404(session: Session, table_id: uuid.UUID) -> DataTable:
    table = visible_table_or_none(session, table_id)
    if table is None or table.archived_at is not None:
        # Treat archived tables the same as missing — matches the
        # preview endpoint's posture.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Table not found",
        )
    return table


def _branch_or_404(
    session: Session,
    datatable_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> DataTableBranch:
    branch = session.scalars(
        select(DataTableBranch).where(
            DataTableBranch.id == branch_id,
            DataTableBranch.datatable_id == datatable_id,
            col(DataTableBranch.archived_at).is_(None),
        )
    ).first()
    if branch is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Branch not found",
        )
    return branch


def _default_branch(session: Session, datatable_id: uuid.UUID) -> DataTableBranch | None:
    return session.scalars(
        select(DataTableBranch)
        .where(DataTableBranch.datatable_id == datatable_id)
        .where(col(DataTableBranch.is_default).is_(True))
        .where(col(DataTableBranch.archived_at).is_(None))
        .limit(1)
    ).first()


def _serialize_checkout(
    *,
    row: DataTableCheckout | None,
    datatable_id: uuid.UUID,
    branch: DataTableBranch,
    user_id: uuid.UUID | None,
) -> DataTableCheckoutRead:
    if row is None:
        return DataTableCheckoutRead(
            id=None,
            datatable_id=datatable_id,
            user_id=user_id,
            branch_id=branch.id,
            branch_name=branch.name,
            transaction_id=None,
            status=CHECKOUT_STATUS_CLEAN,
            synthetic=True,
        )
    return DataTableCheckoutRead(
        id=row.id,
        datatable_id=row.datatable_id,
        user_id=row.user_id,
        branch_id=row.branch_id,
        branch_name=branch.name,
        transaction_id=row.transaction_id,
        status=row.status,
        synthetic=False,
    )


@router.get(
    "/{table_id}/checkout",
    response_model=DataTableCheckoutRead,
)
def get_table_checkout(
    table_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> DataTableCheckoutRead:
    with get_session() as session:
        table = _table_or_404(session, table_id)
        verify_project_access(session, table.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )

        user_uuid = parse_actor(user)
        row = session.scalars(
            select(DataTableCheckout).where(
                DataTableCheckout.datatable_id == table_id,
                DataTableCheckout.user_id == user_uuid,
            )
        ).first()
        if row is not None:
            branch = session.get(DataTableBranch, row.branch_id)
            if branch is None or branch.archived_at is not None:
                # The branch the user was on got archived underneath
                # them. Drop the stale row and fall back to the
                # default branch — saves a round-trip vs. asking the
                # caller to clean up.
                session.delete(row)
                session.commit()
                row = None

        if row is None:
            default = _default_branch(session, table_id)
            if default is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="DataTable has no default branch",
                )
            return _serialize_checkout(
                row=None,
                datatable_id=table_id,
                branch=default,
                user_id=user_uuid,
            )

        branch = session.get(DataTableBranch, row.branch_id)
        # The dead-row sweep above set ``row = None`` whenever the
        # branch was missing or archived, so reaching this point
        # means the branch existed at sweep time. A vanishingly
        # narrow race window between the sweep and this fetch
        # could still produce ``None`` — fall back to the synthetic
        # default rather than ``assert``-ing (which would strip out
        # under ``python -O`` and surface as a 500 with a
        # confusing AttributeError on ``branch.name``).
        if branch is None:
            default = _default_branch(session, table_id)
            if default is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="DataTable has no default branch",
                )
            return _serialize_checkout(
                row=None,
                datatable_id=table_id,
                branch=default,
                user_id=user_uuid,
            )
        return _serialize_checkout(
            row=row,
            datatable_id=table_id,
            branch=branch,
            user_id=user_uuid,
        )


@router.put(
    "/{table_id}/checkout",
    response_model=DataTableCheckoutRead,
)
def set_table_checkout(
    table_id: uuid.UUID,
    body: DataTableCheckoutSet,
    user: AuthUser = Depends(get_current_user),
) -> DataTableCheckoutRead:
    with get_session() as session:
        table = _table_or_404(session, table_id)
        verify_project_access(session, table.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        branch = _branch_or_404(session, table_id, body.branch_id)

        target_status = CHECKOUT_STATUS_CLEAN
        if body.transaction_id is not None:
            txn = session.scalars(
                select(DataTableTransaction).where(
                    DataTableTransaction.id == body.transaction_id,
                    DataTableTransaction.datatable_id == table_id,
                )
            ).first()
            if txn is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Transaction not found in this DataTable",
                )
            if body.transaction_id != branch.head_transaction_id:
                target_status = CHECKOUT_STATUS_DETACHED

        user_uuid = parse_actor(user)
        existing = session.scalars(
            select(DataTableCheckout).where(
                DataTableCheckout.datatable_id == table_id,
                DataTableCheckout.user_id == user_uuid,
            )
        ).first()
        if existing is None:
            existing = DataTableCheckout(
                datatable_id=table_id,
                tenant_id=table.tenant_id,
                user_id=user_uuid,
                branch_id=body.branch_id,
                transaction_id=body.transaction_id,
                status=target_status,
            )
        else:
            existing.branch_id = body.branch_id
            existing.transaction_id = body.transaction_id
            existing.status = target_status
        session.add(existing)
        session.commit()
        session.refresh(existing)
        return _serialize_checkout(
            row=existing,
            datatable_id=table_id,
            branch=branch,
            user_id=user_uuid,
        )


@router.delete(
    "/{table_id}/checkout",
    status_code=status.HTTP_204_NO_CONTENT,
)
def clear_table_checkout(
    table_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        table = _table_or_404(session, table_id)
        verify_project_access(session, table.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        user_uuid = parse_actor(user)
        existing = session.scalars(
            select(DataTableCheckout).where(
                DataTableCheckout.datatable_id == table_id,
                DataTableCheckout.user_id == user_uuid,
            )
        ).first()
        if existing is not None:
            session.delete(existing)
            session.commit()
