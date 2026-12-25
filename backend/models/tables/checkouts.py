"""Per-user branch checkout for a DataTable.

A checkout records "user X is currently working on branch Y of
DataTable Z." The agent SQL path reads checkouts to resolve a
per-(user, table) branch override for reads; the frontend
version-control sidebar drives create/update/delete.

When a DataTable has no persisted checkout row, GET returns a synthetic
record (``synthetic=True``, ``id=None``) pointing at the default branch.
The justification: every call to ``GET /tables/{id}/checkout`` from
the sidebar UI would otherwise be a write to Postgres, and the
common case is users who never interact with branches at all and
just want to see "you're on main." A future shared sidebar will
need to handle the ``id is None`` case on the DataTable side; the
``synthetic`` flag is the discriminator.

Status semantics (CHECK-constrained at the DB layer):

- ``clean``: working state matches the branch's head_transaction_id
  exactly. Default after a fresh checkout.
- ``dirty``: the user has uncommitted changes. Reserved for future
  work-in-progress overlays on top of a branch's head; today edits
  go through the materialize path which always commits.
- ``detached``: the user has pinned a non-head transaction via the
  ``transaction_id`` column. Same shape QDA uses for "I'm reading an
  older commit while still associated with this branch."
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

CHECKOUT_STATUS_CLEAN = "clean"
CHECKOUT_STATUS_DIRTY = "dirty"
CHECKOUT_STATUS_DETACHED = "detached"
ALLOWED_CHECKOUT_STATUSES = frozenset(
    {CHECKOUT_STATUS_CLEAN, CHECKOUT_STATUS_DIRTY, CHECKOUT_STATUS_DETACHED}
)


class DataTableCheckout(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    __tablename__ = "data_table_checkouts"
    __table_args__ = (
        # One checkout per (user, table). Unique constraint here so
        # the natural conflict on a stale upsert surfaces as a clean
        # 409 instead of "row already exists" elsewhere.
        UniqueConstraint(
            "datatable_id",
            "user_id",
            "project_branch_id",
            name="uq_data_table_checkout_datatable_user",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "status IN ('clean', 'dirty', 'detached')",
            name="ck_data_table_checkout_status",
        ),
        Index(
            "ix_data_table_checkouts_datatable_branch",
            "datatable_id",
            "branch_id",
        ),
    )

    datatable_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("data_tables.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    user_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    branch_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("data_table_branches.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    # ``transaction_id`` lets a checkout pin a non-head commit
    # (``?as_of_transaction=`` semantics from the preview endpoint,
    # persisted per user). When set, ``status`` should be
    # ``detached``; the API layer enforces the pairing.
    transaction_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("data_table_transactions.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    status: str = Field(default=CHECKOUT_STATUS_CLEAN, max_length=32)


# ---------------------------------------------------------------------------
# Pydantic shapes for the API
# ---------------------------------------------------------------------------


class DataTableCheckoutSet(SQLModel):
    """PUT body: pin the calling user to ``branch_id`` (and
    optionally a non-head ``transaction_id`` for time-travel)."""

    branch_id: uuid.UUID
    transaction_id: Optional[uuid.UUID] = None


class DataTableCheckoutRead(SQLModel):
    """GET response. Returns either the persisted checkout row or
    a synthetic record for the default branch when no row exists.
    The ``synthetic`` flag tells the UI whether to render an
    "implicit default" badge versus a "you switched to" affordance.
    """

    id: Optional[uuid.UUID]
    datatable_id: uuid.UUID
    user_id: Optional[uuid.UUID]
    branch_id: uuid.UUID
    branch_name: str
    transaction_id: Optional[uuid.UUID]
    status: str
    synthetic: bool


__all__ = [
    "ALLOWED_CHECKOUT_STATUSES",
    "CHECKOUT_STATUS_CLEAN",
    "CHECKOUT_STATUS_DETACHED",
    "CHECKOUT_STATUS_DIRTY",
    "DataTableCheckout",
    "DataTableCheckoutRead",
    "DataTableCheckoutSet",
]
