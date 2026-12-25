"""create service_accounts + extend api_keys for service-account principals

Revision ID: 0075
Revises: 0074
Create Date: 2026-04-19 23:50:00.000000

Machine identities separate from users. Each API key has
exactly one principal, enforced by a CHECK constraint on
api_keys (``user_id`` XOR ``service_account_id``). Making
``user_id`` nullable is safe — every existing row predates this
migration and has ``user_id`` set, so the CHECK passes for all
prior data.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0075"
down_revision: Union[str, None] = "0074"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    cols = [c["name"] for c in inspector.get_columns(table)]
    return column in cols


def _has_constraint(table: str, name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return any(c["name"] == name for c in inspector.get_check_constraints(table))


def upgrade() -> None:
    if not _has_table("service_accounts"):
        op.create_table(
            "service_accounts",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column("name", sa.String(length=128), nullable=False),
            sa.Column("description", sa.String(length=512), nullable=True),
            sa.Column("created_by", sa.Uuid(), nullable=False),
            sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )
        # ``tenant_id`` index is created automatically by the
        # TenantMixin ``Field(index=True)`` annotation on the
        # model; migration avoids creating the same-named index
        # twice to keep SQLModel.metadata.create_all (used in
        # tests) in sync with alembic here.

    if not _has_column("api_keys", "service_account_id"):
        op.add_column(
            "api_keys",
            sa.Column(
                "service_account_id",
                sa.Uuid(),
                sa.ForeignKey("service_accounts.id", ondelete="CASCADE"),
                nullable=True,
            ),
        )
        op.create_index(
            "ix_api_keys_service_account_id",
            "api_keys",
            ["service_account_id"],
        )

    # Make user_id nullable so a service-account-owned key can
    # leave it empty. Every existing row already has user_id set,
    # so the XOR constraint passes after this change.
    op.alter_column("api_keys", "user_id", nullable=True)

    if not _has_constraint("api_keys", "api_keys_principal_xor"):
        op.create_check_constraint(
            "api_keys_principal_xor",
            "api_keys",
            "(user_id IS NOT NULL AND service_account_id IS NULL) OR "
            "(user_id IS NULL AND service_account_id IS NOT NULL)",
        )


def downgrade() -> None:
    if _has_constraint("api_keys", "api_keys_principal_xor"):
        op.drop_constraint("api_keys_principal_xor", "api_keys", type_="check")
    # Any service-account-owned keys would have NULL user_id;
    # flipping back to NOT NULL would break them. In practice the
    # downgrade is only safe before service-account keys exist;
    # if they do, downgrade aborts with an IntegrityError which
    # is the correct signal to the operator.
    op.alter_column("api_keys", "user_id", nullable=False)
    if _has_column("api_keys", "service_account_id"):
        op.drop_index("ix_api_keys_service_account_id", table_name="api_keys")
        op.drop_column("api_keys", "service_account_id")
    if _has_table("service_accounts"):
        op.drop_table("service_accounts")
