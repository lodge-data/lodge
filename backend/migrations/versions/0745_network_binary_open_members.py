"""Keep shared packed graph members open for every disclosed operation."""

from pathlib import Path

from alembic import op

from backend.core.ontology.branch_visibility_arms import visible_rows_sql
from backend.core.ontology.relationship_access_sql import network_relationship_access_sql

revision = "0745"
down_revision = "0744"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = network_relationship_access_sql(projection_scope=True, bounded_ids=False)
    source = source.replace(":projection_id", "p_projection")
    sql = (Path(__file__).parents[1] / "sql" / "0745_network_binary_open_members.sql").read_text()
    properties = visible_rows_sql(
        "ontology_property_values",
        branch="projection_row.project_branch_id",
        where="project_id=projection_row.project_id",
    )
    op.execute(
        sql.replace("__RELATIONSHIP_ACCESS__", source).replace(
            "__PROPERTY_VALUE_SOURCE__", properties
        )
    )


def downgrade() -> None:
    raise RuntimeError("Shared graph artifacts must retain operation admission")
