"""Per-group-value slices of a large summary projection snapshot.

A registered cohort shape can be a superset of many narrower reads: every
program of a season, every position of a gender. Answering one of them from the
shape's snapshot would decode the whole compressed payload (hundreds of
milliseconds for a season-wide cohort) to keep a few rows. This table holds the
same rows split by the value of one group dimension, so a narrower read fetches
and decodes only the slices it names.

One set per shape, replaced as a unit when the shape republishes. Every row of a
set carries the revision it was built at, and the set always includes one marker
row (empty ``value``) naming the dimension, so a reader can tell "this value has
no rows" from "no slices were built". A dimension of ``""`` on the marker records
that the shape was too small to be worth slicing. Like the snapshot, the rows are
a derived cache of the branch's own data: exact-branch scoped, tenant row-level
secured, rebuilt from the branch's rows, never promoted.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Column, ForeignKey, Index, LargeBinary, String, Text
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class SummaryProjectionPartition(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    __tablename__ = "summary_projection_partitions"
    __table_args__ = (
        # One slice per shape, branch and dimension value. Main is NULL, so NULLs must collide.
        Index(
            "uq_summary_projection_partitions_slice",
            "shape_id",
            "project_branch_id",
            "value",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    shape_id: str = Field(sa_column=Column(String(64), nullable=False))
    #: The group dimension the set is split by (``""`` on a marker for an unsliced shape).
    dimension: str = Field(sa_column=Column(String(128), nullable=False))
    #: JSON of the group value this slice holds; ``""`` on the set's marker row.
    value: str = Field(sa_column=Column(Text, nullable=False))
    #: Source revision the whole set was built at.
    revision: str = Field(sa_column=Column(String(64), nullable=False))
    payload: bytes = Field(sa_column=Column(LargeBinary, nullable=False))


__all__ = ["SummaryProjectionPartition"]
