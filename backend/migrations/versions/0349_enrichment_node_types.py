"""Allow the geocode and web_enrich managed-pipeline node types.

The row-enrichment steps (Geocode, Web enrichment) are first-class
pipeline nodes, so ``ck_managed_pipeline_node_type`` must accept their
``node_type`` values.

Revision ID: 0349
Revises: 0348
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0349"
down_revision: Union[str, None] = "0348"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        "node_type IN ("
        "'connector_sync','datatable_materialization','transform_run','operation_run',"
        "'ontology_query','operation_propose','operation_execute','operation_report',"
        "'agent_run','stream_analytics','geocode','web_enrich','quality_check',"
        "'notification','external_webhook','analysis_output'"
        ")",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        "node_type IN ("
        "'connector_sync','datatable_materialization','transform_run','operation_run',"
        "'ontology_query','operation_propose','operation_execute','operation_report',"
        "'agent_run','stream_analytics','quality_check','notification','external_webhook',"
        "'analysis_output'"
        ")",
    )
