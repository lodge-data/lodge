"""Someone acknowledged a failing task in the Library tasks list.

One row per source a person dismissed in one checkout of a project. The row
records the failure that was acknowledged (``dismissed_through``, the newest
run time the person saw, and ``dismissed_run_id`` when the source names its
run). A later failure of the same source, on a newer run, shows again; the
row is not deleted, it just stops matching.

``checkout_branch_id`` is the checkout the person dismissed from (NULL for
Main), because the tasks list is read per checkout and a branch's failures
are its own. ``project_branch_id`` exists only because the unbranched plane's
contract requires the column with a NULL-only check; see
``UNBRANCHED_PLANE_TABLES``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, String, Uuid
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow

#: Longest source key: a kind word, a colon and a UUID or a pipeline type.
SOURCE_KEY_MAX_LENGTH = 200


class RunAttentionDismissal(UUIDMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "run_attention_dismissals"
    __table_args__ = (
        CheckConstraint("project_branch_id IS NULL", name="ck_run_attention_dismissals_unbranched"),
        # One acknowledgement per source per checkout. NULLS NOT DISTINCT means
        # "Main is one checkout". project_branch_id is always NULL, and tenant_id
        # is copied from the project, so neither collapses rows that should stay
        # apart; project_branch_id is listed so the key names the branch plane.
        Index(
            "uq_run_attention_dismissals_source",
            "tenant_id",
            "project_id",
            "project_branch_id",
            "checkout_branch_id",
            "source_key",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    # Always NULL; see the module docstring.
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="SET NULL"), nullable=True, index=True
        ),
    )
    # No foreign key: the unbranched plane keeps its rows when a branch is
    # deleted. A deleted branch is never checked out again, so its rows never
    # match a read and stay inert.
    checkout_branch_id: Optional[uuid.UUID] = Field(
        default=None, sa_column=Column(Uuid(), nullable=True, index=True)
    )
    source_key: str = Field(
        sa_column=Column(String(SOURCE_KEY_MAX_LENGTH), nullable=False),
    )
    dismissed_through: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    dismissed_run_id: Optional[uuid.UUID] = Field(default=None, nullable=True)
    dismissed_by_user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    dismissed_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


__all__ = ["SOURCE_KEY_MAX_LENGTH", "RunAttentionDismissal"]
