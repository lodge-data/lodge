"""Marking assignments: the classification instances the read gate consults.

The table 0449 deliberately left out, added now with the gate that enforces it.
Shipping it earlier would have recorded "this record is restricted" while every
read ignored the row, which is an operator-visible protection that protects
nothing.

Not branch-scoped, which corrects the original sketch. A classification that
varied between a branch and Main would make branching an escape: create a branch,
read the row without its marking, and the control is gone. Same reason
``asset_permissions`` and ``tenant_role_grants`` are Main-only.

``marking_id`` is ``ON DELETE RESTRICT``: a marking with live assignments cannot
be deleted out from under them, because the alternative is a cascade that silently
declassifies data. ``parent_assignment_id`` is ``ON DELETE CASCADE`` in the other
direction: retracting a parent assignment must take its derived children with it,
or propagation leaves classifications behind that nothing can explain.

No backfill. The ``__lodge_policy__`` blocks in entity properties are a different
mechanism -- a per-record capability requirement, not a classification -- and they
keep working exactly as they did. Converting them is a change of meaning, not a
migration, and the two enforcement paths run side by side.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0450"
down_revision: Union[str, None] = "0449"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ORIGINS = ("manual", "inherited", "derived", "reconciled", "import")


def upgrade() -> None:
    op.create_table(
        "access_marking_assignments",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column(
            "marking_id",
            sa.Uuid(),
            sa.ForeignKey("access_markings.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("target_kind", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("property_name", sa.String(length=200), nullable=True),
        sa.Column(
            "origin", sa.String(length=16), nullable=False, server_default=sa.text("'manual'")
        ),
        sa.Column(
            "parent_assignment_id",
            sa.Uuid(),
            sa.ForeignKey("access_marking_assignments.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("sealed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "assigned_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            f"origin IN ({', '.join(repr(o) for o in _ORIGINS)})",
            name="ck_access_marking_assignment_origin",
        ),
        sa.CheckConstraint(
            "length(btrim(target_kind)) > 0",
            name="ck_access_marking_assignment_target_kind_present",
        ),
        sa.CheckConstraint(
            "(origin IN ('inherited', 'derived')) = (parent_assignment_id IS NOT NULL)",
            name="ck_access_marking_assignment_parent_matches_origin",
        ),
    )
    # NULLS NOT DISTINCT as raw DDL: `property_name` is NULL for every
    # object-level assignment, so under the default the same marking could be
    # applied to one object repeatedly and removal would have to guess which row
    # it meant. The columns it merges on are otherwise all NOT NULL, so it can
    # only ever collapse a genuine duplicate.
    op.execute(
        sa.text(
            "ALTER TABLE access_marking_assignments "
            "ADD CONSTRAINT uq_access_marking_assignment_target "
            "UNIQUE NULLS NOT DISTINCT (target_kind, target_id, property_name, marking_id)"
        )
    )
    op.create_index(
        "ix_access_marking_assignment_target",
        "access_marking_assignments",
        ["target_kind", "target_id"],
    )
    op.create_index(
        "ix_access_marking_assignment_marking", "access_marking_assignments", ["marking_id"]
    )
    op.create_index(
        "ix_access_marking_assignment_parent",
        "access_marking_assignments",
        ["parent_assignment_id"],
    )
    op.create_index(
        "ix_access_marking_assignments_target_id", "access_marking_assignments", ["target_id"]
    )
    op.create_index(
        "ix_access_marking_assignments_target_kind", "access_marking_assignments", ["target_kind"]
    )
    op.create_index(
        "ix_access_marking_assignments_tenant_id", "access_marking_assignments", ["tenant_id"]
    )
    op.create_index(
        "ix_access_marking_assignments_assigned_by",
        "access_marking_assignments",
        ["assigned_by"],
    )


def downgrade() -> None:
    op.drop_table("access_marking_assignments")
