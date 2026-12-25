"""Add stream analytics pipeline node type.

Revision ID: 0325
Revises: 0324
"""

from alembic import op

revision = "0325"
down_revision = "0324"
branch_labels = None
depends_on = None

_NODE_TYPES_WITH_STREAM_ANALYTICS = (
    "'connector_sync','datatable_materialization','transform_run','operation_run',"
    "'agent_run','stream_analytics','quality_check','notification','external_webhook',"
    "'analysis_output'"
)

_NODE_TYPES_WITHOUT_STREAM_ANALYTICS = (
    "'connector_sync','datatable_materialization','transform_run','operation_run',"
    "'agent_run','quality_check','notification','external_webhook','analysis_output'"
)


def upgrade() -> None:
    op.drop_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        f"node_type IN ({_NODE_TYPES_WITH_STREAM_ANALYTICS})",
    )


def downgrade() -> None:
    op.execute("DELETE FROM managed_pipeline_nodes WHERE node_type = 'stream_analytics'")
    op.drop_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        f"node_type IN ({_NODE_TYPES_WITHOUT_STREAM_ANALYTICS})",
    )
