"""Add explicit interactive-network capability to embed tokens.

Revision ID: 0378
Revises: 0377
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0378"
down_revision = "0377"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "asset_embed_tokens",
        sa.Column(
            "content_mode",
            sa.String(length=32),
            nullable=False,
            server_default="snapshot",
        ),
    )
    op.create_check_constraint(
        "ck_asset_embed_tokens_content_mode",
        "asset_embed_tokens",
        "content_mode IN ('snapshot', 'interactive_network')",
    )
    op.create_table(
        "public_embed_telemetry",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("embed_token_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column(
            "properties",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["embed_token_id"],
            ["asset_embed_tokens.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_public_embed_telemetry_token_created",
        "public_embed_telemetry",
        ["embed_token_id", "created_at"],
    )
    op.create_index(
        "ix_public_embed_telemetry_tenant_event_created",
        "public_embed_telemetry",
        ["tenant_id", "event_type", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_public_embed_telemetry_tenant_event_created",
        table_name="public_embed_telemetry",
    )
    op.drop_index(
        "ix_public_embed_telemetry_token_created",
        table_name="public_embed_telemetry",
    )
    op.drop_table("public_embed_telemetry")
    op.drop_constraint(
        "ck_asset_embed_tokens_content_mode",
        "asset_embed_tokens",
        type_="check",
    )
    op.drop_column("asset_embed_tokens", "content_mode")
