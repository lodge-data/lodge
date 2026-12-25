"""Branches for DataTables.

A branch is a movable pointer at a row in
``data_table_transactions``. Switching to a branch redirects the
read path to that branch's ``head_transaction_id``; merging brings
two branches' commit histories together.

Each DataTable starts with one branch named ``"main"`` flagged
``is_default=True``. The data migration backfills a main branch
pointing at every existing DataTable's ``live_transaction_id``.
The branch's ``head_transaction_id`` is nullable for the brief
  window after a brand-new table is created but before its first
  transaction is committed (today's ingest path commits inside the
  same request, so this only opens up if a future async path
  defers transaction creation). The ``ON DELETE SET NULL`` on
  ``head_transaction_id``'s FK protects branches from being orphaned
  if a transaction row is removed (which today only happens through
retention pruning).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

import sqlalchemy as sa
from pydantic import field_validator
from sqlalchemy import Column, ForeignKey, Index, Text, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import (
    ArchiveMixin,
    ProjectBranchMixin,
    TenantMixin,
    TimestampMixin,
    UUIDMixin,
)

# Reserved branch name. Auto-created for every DataTable; can be
# renamed but the ``is_default=True`` flag stays with whichever
# branch is currently default. The unique partial index in
# ``__table_args__`` enforces "exactly one default per datatable."
DEFAULT_BRANCH_NAME = "main"


class DataTableBranch(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    ArchiveMixin,
    SQLModel,
    table=True,
):
    """Movable pointer at a transaction in a DataTable's history."""

    __tablename__ = "data_table_branches"
    __table_args__ = (
        # Branch names are unique within a single DataTable. Different
        # tables can each have a "main".
        UniqueConstraint(
            "datatable_id",
            "name",
            "project_branch_id",
            name="uq_data_table_branch_datatable_name",
            postgresql_nulls_not_distinct=True,
        ),
        # Hot lookup: "what's the head of branch X" — covered by an
        # index on (datatable_id, head_transaction_id) so the read
        # path can locate the parquet pointer without a separate
        # join through the transactions table.
        Index(
            "ix_data_table_branches_datatable_head",
            "datatable_id",
            "head_transaction_id",
        ),
        # Exactly one default branch per datatable. Partial index
        # so non-default branches don't collide.
        Index(
            "uq_data_table_branches_default_per_datatable",
            "datatable_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=sa.text("is_default"),
        ),
    )

    datatable_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("data_tables.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    name: str = Field(max_length=128, index=True)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    head_transaction_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey(
                "data_table_transactions.id",
                ondelete="SET NULL",
                name="fk_data_table_branches_head_transaction_id",
            ),
            nullable=True,
            index=True,
        ),
    )
    is_default: bool = Field(default=False, index=True)
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )


# ---------------------------------------------------------------------------
# Pydantic shapes for the API
# ---------------------------------------------------------------------------


def _trim_or_none(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed or None


class DataTableBranchCreate(SQLModel):
    """POST body for ``/tables/{datatable_id}/branches``.

    ``from_transaction_id`` is optional — when omitted, the new
    branch starts at the current default branch's head, which is
    the most common "branch off main" intent. Specifying a
    transaction id supports historical branches (branch from any
    past commit).
    """

    name: str = Field(min_length=1, max_length=128)
    description: Optional[str] = Field(default=None, max_length=4096)
    from_transaction_id: Optional[uuid.UUID] = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("name must not be empty")
        return trimmed

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: Optional[str]) -> Optional[str]:
        return _trim_or_none(value)


class DataTableBranchUpdate(SQLModel):
    """PATCH body. Renaming a branch is allowed; moving the head
    pointer is intentionally not — switching to a different
    transaction is a separate ``checkout`` operation so
    the read-path cache invalidation can run alongside."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    description: Optional[str] = Field(default=None, max_length=4096)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("name must not be empty")
        return trimmed

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: Optional[str]) -> Optional[str]:
        return _trim_or_none(value)


class DataTableBranchRead(SQLModel):
    """API read shape. ``tenant_id`` dropped (scoping concern only)."""

    id: uuid.UUID
    datatable_id: uuid.UUID
    name: str
    description: Optional[str]
    head_transaction_id: Optional[uuid.UUID]
    is_default: bool
    archived_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


__all__ = [
    "DEFAULT_BRANCH_NAME",
    "DataTableBranch",
    "DataTableBranchCreate",
    "DataTableBranchRead",
    "DataTableBranchUpdate",
]
