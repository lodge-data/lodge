"""create domain_events table

Revision ID: 0036
Revises: 0035
Create Date: 2026-04-18 12:00:00.000000

Append-only stream of service-layer mutations. Consumers tail this
table (or subscribe in-process) to derive activity feed, search index,
lineage, webhook delivery, and other event-driven projections.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0036"
down_revision: Union[str, None] = "0035"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "domain_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "actor_id",
            sa.Uuid(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column("verb", sa.String(length=128), nullable=False),
        sa.Column("asset_kind", sa.String(length=64), nullable=True),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id"),
            nullable=True,
        ),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "emitted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_domain_events_tenant_id", "domain_events", ["tenant_id"])
    op.create_index("ix_domain_events_actor_id", "domain_events", ["actor_id"])
    op.create_index("ix_domain_events_verb", "domain_events", ["verb"])
    op.create_index("ix_domain_events_asset_kind", "domain_events", ["asset_kind"])
    op.create_index("ix_domain_events_asset_id", "domain_events", ["asset_id"])
    op.create_index("ix_domain_events_project_id", "domain_events", ["project_id"])
    op.create_index("ix_domain_events_emitted_at", "domain_events", ["emitted_at"])
    # Composite supports the primary read pattern: "the activity feed
    # for this asset, newest first".
    op.create_index(
        "ix_domain_events_asset_emitted",
        "domain_events",
        ["asset_kind", "asset_id", "emitted_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_domain_events_asset_emitted", table_name="domain_events")
    op.drop_index("ix_domain_events_emitted_at", table_name="domain_events")
    op.drop_index("ix_domain_events_project_id", table_name="domain_events")
    op.drop_index("ix_domain_events_asset_id", table_name="domain_events")
    op.drop_index("ix_domain_events_asset_kind", table_name="domain_events")
    op.drop_index("ix_domain_events_verb", table_name="domain_events")
    op.drop_index("ix_domain_events_actor_id", table_name="domain_events")
    op.drop_index("ix_domain_events_tenant_id", table_name="domain_events")
    op.drop_table("domain_events")
