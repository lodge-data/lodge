"""Keep every publish of an app template as an immutable version; record install provenance.

Each existing listing's snapshot becomes its version 1, and each existing
install is placed on it. An existing install's ``installed_ids`` are matched
from its report by kind and template name. Its ``base_app`` is empty: the app
source it started from was never kept, so an update treats every file it and
the template both have but that differs as a conflict for the installer to
resolve.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0937_app_template_versions"
down_revision = "0936_outbox_send_after"
branch_labels = None
depends_on = None

_EMPTY_BASE = """'{"source_files": {}, "source_directories": [], "dependencies": {}}'::jsonb"""


def upgrade() -> None:
    op.create_table(
        "app_template_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True, index=True),
        sa.Column(
            "template_id",
            sa.Uuid(),
            sa.ForeignKey("app_templates.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("definition", JSONB(), nullable=False),
        sa.Column("contents", JSONB(), nullable=False),
        sa.Column(
            "published_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("template_id", "version", name="uq_app_template_version"),
    )
    for table in tenant_tables(op.get_bind()):
        if table.name == "app_template_versions":
            for statement in install_statements(table):
                op.execute(statement)
    op.execute(
        """INSERT INTO app_template_versions
               (id, tenant_id, template_id, version, definition, contents, published_by,
                published_at)
           SELECT gen_random_uuid(), tenant_id, id, 1, definition, contents, published_by,
                  published_at
           FROM app_templates"""
    )
    op.add_column(
        "app_templates", sa.Column("version", sa.Integer(), nullable=False, server_default="1")
    )
    op.alter_column("app_templates", "version", server_default=None)
    op.drop_column("app_templates", "definition")
    op.drop_column("app_templates", "contents")

    op.add_column(
        "app_template_installs",
        sa.Column(
            "version_id",
            sa.Uuid(),
            sa.ForeignKey("app_template_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_app_template_installs_version_id", "app_template_installs", ["version_id"]
    )
    op.add_column(
        "app_template_installs",
        sa.Column("base_app", JSONB(), nullable=False, server_default=sa.text(_EMPTY_BASE)),
    )
    op.add_column(
        "app_template_installs",
        sa.Column(
            "installed_ids", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
    )
    op.add_column(
        "app_template_installs",
        sa.Column("updates", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    op.alter_column("app_template_installs", "base_app", server_default=None)
    op.alter_column("app_template_installs", "installed_ids", server_default=None)
    op.execute(
        """UPDATE app_template_installs i SET version_id = v.id
           FROM app_template_versions v WHERE v.template_id = i.template_id"""
    )
    op.execute(
        """UPDATE app_template_installs i SET installed_ids = COALESCE((
               SELECT jsonb_object_agg(entry->>'source_id', item->>'id')
               FROM jsonb_array_elements(COALESCE(i.report->'installed', '[]'::jsonb)) item,
                    app_template_versions v,
                    jsonb_each(v.definition) kinds(key, entries),
                    jsonb_array_elements(
                        CASE WHEN jsonb_typeof(entries) = 'array' THEN entries
                             ELSE '[]'::jsonb END
                    ) entry
               WHERE v.id = i.version_id
                 AND jsonb_typeof(entry) = 'object'
                 AND entry->>'kind' = item->>'kind'
                 AND entry->>'label' = item->>'template_name'
           ), '{}'::jsonb)"""
    )


def downgrade() -> None:
    op.drop_index("ix_app_template_installs_version_id", table_name="app_template_installs")
    for column in ("updates", "installed_ids", "base_app", "version_id"):
        op.drop_column("app_template_installs", column)
    op.add_column(
        "app_templates",
        sa.Column("definition", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.add_column(
        "app_templates",
        sa.Column("contents", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.execute(
        """UPDATE app_templates t SET definition = v.definition, contents = v.contents
           FROM app_template_versions v WHERE v.template_id = t.id AND v.version = t.version"""
    )
    op.drop_column("app_templates", "version")
    op.drop_table("app_template_versions")
