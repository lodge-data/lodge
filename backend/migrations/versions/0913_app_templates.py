"""App templates: the catalog of published template projects and their installs.

Creates ``app_templates`` (one row per published template project with the
installable definitions as published, archived on unpublish) and
``app_template_installs`` (one row per install, with the chosen bindings and
the full install report). Both are Main-only project tables with no
``project_branch_id``. Tenant row security is installed like every other
tenant table.

Revision ID: 0913_app_templates
Revises: 0912_users_fk_indexes
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0913_app_templates"
down_revision = "0912_users_fk_indexes"
branch_labels = None
depends_on = None

_TEMPLATES = "app_templates"
_INSTALLS = "app_template_installs"


def upgrade() -> None:
    op.create_table(
        _TEMPLATES,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("visibility", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("definition", JSONB(), nullable=False),
        sa.Column(
            "published_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "visibility IN ('organization','everyone')", name="ck_app_templates_visibility"
        ),
    )
    op.create_index(f"ix_{_TEMPLATES}_tenant_id", _TEMPLATES, ["tenant_id"])
    op.create_index(f"ix_{_TEMPLATES}_published_by", _TEMPLATES, ["published_by"])

    op.create_table(
        _INSTALLS,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "template_id",
            sa.Uuid(),
            sa.ForeignKey("app_templates.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "app_workspace_id",
            sa.Uuid(),
            sa.ForeignKey("app_workspaces.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("bindings", JSONB(), nullable=False),
        sa.Column("report", JSONB(), nullable=False),
        sa.Column(
            "installed_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("installed_at", sa.DateTime(timezone=True), nullable=False),
    )
    for column in ("tenant_id", "template_id", "project_id", "app_workspace_id", "installed_by"):
        op.create_index(f"ix_{_INSTALLS}_{column}", _INSTALLS, [column])

    for table in tenant_tables(op.get_bind()):
        if table.name in (_TEMPLATES, _INSTALLS):
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_INSTALLS)
    op.drop_table(_TEMPLATES)
