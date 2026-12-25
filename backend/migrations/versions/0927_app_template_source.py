"""Give each source app an independent store listing and screenshot collection."""

import sqlalchemy as sa
from alembic import op

revision = "0927_app_template_source"
down_revision = "0926_app_template_category"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("app_templates", sa.Column("source_app_id", sa.Uuid()))
    op.execute("""UPDATE app_templates SET source_app_id =
        (definition->'apps'->0->>'source_id')::uuid""")
    op.alter_column("app_templates", "source_app_id", nullable=False)
    constraint = next(
        entry["name"]
        for entry in sa.inspect(op.get_bind()).get_unique_constraints("app_templates")
        if entry["column_names"] == ["project_id"]
    )
    op.drop_constraint(constraint, "app_templates", type_="unique")
    op.create_unique_constraint(
        "uq_app_template_source", "app_templates", ["project_id", "source_app_id"]
    )
    op.add_column("app_template_screenshots", sa.Column("source_app_id", sa.Uuid()))
    op.execute("""UPDATE app_template_screenshots s SET source_app_id = t.source_app_id
        FROM app_templates t WHERE t.project_id = s.project_id""")
    op.execute("""UPDATE app_template_screenshots s SET source_app_id = a.id
        FROM (SELECT project_id, (array_agg(id))[1] AS id FROM app_workspaces
              WHERE archived_at IS NULL AND project_branch_id IS NULL
              GROUP BY project_id HAVING count(*) = 1) a
        WHERE s.project_id = a.project_id AND s.source_app_id IS NULL""")


def downgrade() -> None:
    op.create_unique_constraint("app_templates_project_id_key", "app_templates", ["project_id"])
    op.drop_constraint("uq_app_template_source", "app_templates", type_="unique")
    op.drop_column("app_templates", "source_app_id")
    op.drop_column("app_template_screenshots", "source_app_id")
