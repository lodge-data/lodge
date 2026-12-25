"""Durable last-complete serving state of cohort summary projections.

A public read of a cohort summary projection is answered from a packed
projection that a worker built once. Redis holds the hot copy, with a TTL and a
byte budget, because Redis is small and shared with the job broker: the cache
must never be able to fill it. This row is the durable copy. A read that misses
Redis reads it here (and repopulates Redis), so the answer does not depend on
the cache being warm, however long ago the shape was built.

One row per registered shape: ``shape_id`` hashes the shape and its branch, and
a publish replaces the row, so a superseded revision is gone in the same
transaction and storage is bounded by the registry (idle and inactive-branch
shapes are collected with their row). The payloads are the same compressed
bytes Redis holds. The row carries ``project_branch_id`` and is registered in
``EXACT_BRANCH_SCOPE_TABLES`` so a branch reads and writes only its own copy.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import BigInteger, Column, ForeignKey, Index, LargeBinary, String, Text, text
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class SummaryProjectionSnapshot(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    __tablename__ = "summary_projection_snapshots"
    __table_args__ = (
        # One row per shape and branch. Main is NULL, so NULLs must collide.
        Index(
            "uq_summary_projection_snapshots_shape",
            "shape_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    shape_id: str = Field(sa_column=Column(String(64), nullable=False))
    #: Source revision the payloads were built at; the reader compares it with
    #: the current revision to label the answer fresh or last-complete.
    revision: str = Field(sa_column=Column(String(64), nullable=False))
    #: The Redis key prefix of this revision, so a repopulated hot copy lands
    #: where a current-revision reader looks for it.
    cache_prefix: str = Field(sa_column=Column(Text, nullable=False))
    index_payload: Optional[bytes] = Field(default=None, sa_column=Column(LargeBinary))
    summaries_payload: Optional[bytes] = Field(default=None, sa_column=Column(LargeBinary))
    payload_bytes: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, default=0, server_default=text("0")),
    )


__all__ = ["SummaryProjectionSnapshot"]
