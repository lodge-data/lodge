"""tenant_secrets table

Revision ID: 0099
Revises: 0098
Create Date: 2026-04-27 13:55:00.000000

Per-tenant encrypted-at-rest secrets store. Values are Fernet-wrapped
at the service layer using the same key as connector
credentials and webhook secrets — single rotation point on
``EXPISCOR_SECRET_KEY`` unwinds every encrypted store.

CASCADE on tenant delete: deleting a tenant sweeps its secrets along
with everything else. Orphaned-tenant credential material would be
operationally meaningless and a footgun (no parent to rotate against).

Note: this file was originally numbered 0098 alongside
``0098_project_delete_cascade.py`` (parallel-PR collision). The
collision left both files claiming revision "0098" with the same
``down_revision = "0097"``, which broke alembic startup with
"multiple head revisions" on every fresh deploy. This file was
renamed and bumped to 0099. Existing prod databases that already
applied the original 0098 have ``tenant_secrets`` in place; the
``upgrade()`` below detects that and stamps cleanly forward.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0099"
down_revision = "0098"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Defensive idempotency: when this migration was originally numbered
    # 0098, prod databases applied it before the rename. Those databases
    # now sit at alembic_version=0098 with the table in place. Running
    # the script again would CREATE TABLE + duplicate the schema, which
    # fails. Inspect first; only create when actually missing.
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "tenant_secrets" in inspector.get_table_names():
        return

    op.create_table(
        "tenant_secrets",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "tenant_id",
            sa.UUID(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("ciphertext", sa.String(length=8192), nullable=False),
        sa.Column(
            "created_by_user_id",
            sa.UUID(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "key", name="uq_tenant_secrets_tenant_key"),
    )
    op.create_index(
        "ix_tenant_secrets_tenant_id",
        "tenant_secrets",
        ["tenant_id"],
        unique=False,
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "tenant_secrets" not in inspector.get_table_names():
        return
    op.drop_index("ix_tenant_secrets_tenant_id", table_name="tenant_secrets")
    op.drop_table("tenant_secrets")
