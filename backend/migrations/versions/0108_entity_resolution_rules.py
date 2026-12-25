"""entity_resolution_rules

Revision ID: 0108
Revises: 0107
Create Date: 2026-04-28 00:00:00.000000

Tenant-level entity-resolution dedup rules. Each rule says
"two ``Person`` rows are duplicates when their ``email`` values
match exactly" or "two ``Organization`` rows are duplicates
when their normalized ``name`` matches".

Rules stack: a tenant can define multiple rules per entity_type;
the resolution helper returns candidates that match ANY rule
(union semantics).

This migration ships ``exact`` + ``normalized`` match kinds.
``similarity`` (fuzzy / Jaccard / Levenshtein) is intentionally
excluded until there is corpus evidence for algorithm and threshold
choices.

No automatic merge: that is destructive and requires a review surface
with rollback.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0108"
down_revision: Union[str, None] = "0107"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("entity_resolution_rules"):
        return
    op.create_table(
        "entity_resolution_rules",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("entity_type_name", sa.String(length=64), nullable=False),
        sa.Column("rule_kind", sa.String(length=32), nullable=False),
        sa.Column("match_property", sa.String(length=64), nullable=False),
        sa.Column(
            "enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.CheckConstraint(
            "rule_kind IN ('exact','normalized')",
            name="ck_entity_resolution_rule_kind",
        ),
    )
    # Hot-path read shape: "what rules apply to entity_type X
    # in tenant Y?" runs on every dedup-candidate lookup.
    op.create_index(
        "ix_entity_resolution_tenant_type",
        "entity_resolution_rules",
        ["tenant_id", "entity_type_name"],
    )
    # Operator-friendly: a (tenant, entity_type, rule_kind,
    # match_property) tuple is the natural identity of a rule.
    # Same scope can't be defined twice — collapse via PATCH on
    # ``enabled`` instead.
    op.create_index(
        "uq_entity_resolution_scope",
        "entity_resolution_rules",
        ["tenant_id", "entity_type_name", "rule_kind", "match_property"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    op.drop_index("uq_entity_resolution_scope", table_name="entity_resolution_rules")
    op.drop_index("ix_entity_resolution_tenant_type", table_name="entity_resolution_rules")
    op.drop_table("entity_resolution_rules")
