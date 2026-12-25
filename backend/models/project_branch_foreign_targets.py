"""Main rows a branch wrote facts on without copying them first.

A branch fact (a property value, an identifier claim, an embedding, ...) may
point at an entity or relationship the branch never copied on write, so its
target is a Main row. Finding those facts from the fact side means scanning
every branch fact. Statement-level triggers on the fact tables record each
``(branch, table, target)`` here as the rows are written instead, so a merge
reads them in O(changes). See docs/project-branch-layered-main.md.

The registry is a candidate set: a fact recorded here may have been deleted or
repointed since. Readers that need live facts confirm them through the fact
table's target index (``foreign_targets(..., live_only=True)``).
"""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, Column, ForeignKey, Text
from sqlmodel import Field, SQLModel


class ProjectBranchForeignTarget(SQLModel, table=True):
    __tablename__ = "project_branch_foreign_targets"
    __table_args__ = (
        CheckConstraint(
            "target_kind IN ('entity','relationship')",
            name="ck_project_branch_foreign_target_kind",
        ),
    )

    branch_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        )
    )
    table_name: str = Field(sa_column=Column(Text, primary_key=True, nullable=False))
    target_kind: str = Field(sa_column=Column(Text, primary_key=True, nullable=False))
    target_id: uuid.UUID = Field(primary_key=True, nullable=False)
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )


__all__ = ["ProjectBranchForeignTarget"]
