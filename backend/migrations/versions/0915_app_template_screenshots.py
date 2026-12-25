"""App template store listings: screenshots and the names of what a template adds.

Adds ``app_templates.contents``, the names a listing shows under "What it adds"
(set at publish, backfilled here from each published snapshot), and creates
``app_template_screenshots``, one row per image on a template project's
listing, in order. The image bytes are in object storage. A Main-only project
table with no ``project_branch_id``. Tenant row security is installed like
every other tenant table.

Revision ID: 0915_app_template_screenshots
Revises: 0914_operation_run_idempotency
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0915_app_template_screenshots"
down_revision = "0914_operation_run_idempotency"
branch_labels = None
depends_on = None

_TABLE = "app_template_screenshots"


#: Snapshot kind -> JSON path of its listed names; actions use display names.
_CONTENT_PATHS = {
    "operation_types": "$.operation_types[*].payload.display_name",
    "rules": "$.rules[*].label",
    "pipelines": "$.pipelines[*].label",
    "agent_tasks": "$.agent_tasks[*].label",
    "functions": "$.functions[*].label",
    "connectors": "$.connectors[*].label",
}


def upgrade() -> None:
    op.add_column(
        "app_templates",
        sa.Column("contents", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    pairs = ", ".join(
        f"'{kind}', jsonb_path_query_array(definition, '{path}')"
        for kind, path in _CONTENT_PATHS.items()
    )
    op.execute(f"UPDATE app_templates SET contents = jsonb_build_object({pairs})")

    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column("content_type", sa.String(length=32), nullable=False),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for column in ("tenant_id", "project_id", "created_by"):
        op.create_index(f"ix_{_TABLE}_{column}", _TABLE, [column])

    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_TABLE)
    op.drop_column("app_templates", "contents")
