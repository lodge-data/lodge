"""Attribute self-serve signups to the published app whose badge sent them.

``public_app_badges`` keeps each hosted app's "Built with Lodge" badge: an
opaque referral code and whether the badge shows. Every app with a live
publication gets one now, shown, with a new code. ``self_serve_signups``
gains the first-touch attribution a signup brings: the referral code and
whether it resolved, the referring organization and app, the campaign tags
and the first-touch time. Every new column is nullable, so no default is
needed and existing signups read as unattributed.
"""

import sqlalchemy as sa
from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0938_app_badge_attribution"
down_revision = "0937_app_template_versions"
branch_labels = None
depends_on = None

_SIGNUP_COLUMNS = (
    ("referral_code", sa.String(length=64)),
    ("referral_status", sa.String(length=16)),
    ("referral_app_workspace_id", sa.Uuid()),
    ("utm_source", sa.String(length=128)),
    ("utm_medium", sa.String(length=128)),
    ("utm_campaign", sa.String(length=128)),
    ("first_touch_at", sa.DateTime(timezone=True)),
)


def _create_badges() -> None:
    op.create_table(
        "public_app_badges",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True, index=True),
        sa.Column(
            "app_workspace_id",
            sa.Uuid(),
            sa.ForeignKey("app_workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("referral_code", sa.Text(), nullable=False),
        sa.Column("shown", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("app_workspace_id", name="uq_public_app_badges_workspace"),
        sa.UniqueConstraint("referral_code", name="uq_public_app_badges_referral_code"),
        sa.CheckConstraint(
            "referral_code ~ '^lr_[0-9a-f]{16}$'", name="ck_public_app_badges_referral_code"
        ),
    )
    for table in tenant_tables(op.get_bind()):
        if table.name == "public_app_badges":
            for statement in install_statements(table):
                op.execute(statement)
    op.execute(
        """INSERT INTO public_app_badges
               (id, tenant_id, app_workspace_id, referral_code, shown, created_at, updated_at)
           SELECT gen_random_uuid(), p.tenant_id, p.app_workspace_id,
                  'lr_' || substr(md5(gen_random_uuid()::text), 1, 16), true,
                  clock_timestamp(), clock_timestamp()
           FROM public_app_publications p
           WHERE p.revoked_at IS NULL"""
    )


def _add_signup_attribution() -> None:
    for name, column_type in _SIGNUP_COLUMNS:
        op.add_column("self_serve_signups", sa.Column(name, column_type, nullable=True))
    op.add_column(
        "self_serve_signups",
        sa.Column(
            "referral_tenant_id",
            sa.Uuid(),
            sa.ForeignKey("tenants.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        "ck_self_serve_signups_referral_status",
        "self_serve_signups",
        "referral_status IS NULL OR referral_status IN ('resolved', 'unresolved')",
    )
    op.create_index(
        "ix_self_serve_signups_referral",
        "self_serve_signups",
        ["referral_tenant_id", "referral_app_workspace_id"],
        postgresql_where=sa.text("referral_status IS NOT NULL"),
    )


def upgrade() -> None:
    _create_badges()
    _add_signup_attribution()


def downgrade() -> None:
    op.drop_index("ix_self_serve_signups_referral", table_name="self_serve_signups")
    op.drop_constraint("ck_self_serve_signups_referral_status", "self_serve_signups", type_="check")
    op.drop_column("self_serve_signups", "referral_tenant_id")
    for name, _column_type in reversed(_SIGNUP_COLUMNS):
        op.drop_column("self_serve_signups", name)
    op.drop_table("public_app_badges")
