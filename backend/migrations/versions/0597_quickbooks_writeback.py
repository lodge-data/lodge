"""QuickBooks accounting writeback destinations and provider receipts.

Revision ID: 0597
Revises: 0596
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0597"
down_revision = "0596"
branch_labels = None
depends_on = None

NODE_TYPES = (
    "connector_sync",
    "datatable_materialization",
    "transform_run",
    "function_run",
    "ontology_query",
    "model_predict",
    "agent_run",
    "stream_analytics",
    "geocode",
    "web_enrich",
    "quality_check",
    "notification",
    "external_webhook",
    "property_writeback",
)
TARGETS = ("notification", "alert_channel", "webhook_subscription", "email")

ADAPTERS = (
    "noop",
    "notification",
    "webhook",
    "email",
    "function",
    "agent_task",
    "model_inference",
    "media_comparison",
    "observation_identity_correction",
    "resource_task",
    "route_planning",
)


def _constraint(table: str, name: str, field: str, values: tuple[str, ...]) -> None:
    op.drop_constraint(name, table, type_="check")
    allowed = ",".join(f"'{value}'" for value in values)
    if table == "managed_pipeline_nodes":
        op.execute(
            "ALTER TABLE managed_pipeline_nodes "
            "ADD CONSTRAINT ck_managed_pipeline_node_type "
            f"CHECK (node_type IN ({allowed})) NOT VALID"
        )
    else:
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({field} IN ({allowed})) NOT VALID"
        )


def upgrade() -> None:
    op.create_table(
        "connector_writeback_receipts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "connector_id",
            sa.Uuid(),
            sa.ForeignKey("connector_configs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("request_key", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("request", JSONB(), nullable=False),
        sa.Column("response", JSONB()),
        sa.Column("last_failure", JSONB()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_connector_writeback_receipts_tenant_id", "connector_writeback_receipts", ["tenant_id"]
    )
    op.create_index(
        "ix_connector_writeback_receipts_project_id", "connector_writeback_receipts", ["project_id"]
    )
    op.create_index(
        "ix_connector_writeback_receipts_connector_id",
        "connector_writeback_receipts",
        ["connector_id"],
    )
    _constraint(
        "ontology_operation_type_definitions",
        "ck_ontology_operation_type_adapter",
        "execution_adapter",
        (*ADAPTERS, "quickbooks"),
    )
    _constraint(
        "managed_pipeline_nodes",
        "ck_managed_pipeline_node_type",
        "node_type",
        (*NODE_TYPES, "quickbooks_writeback"),
    )
    _constraint(
        "managed_pipeline_writeback_effects",
        "ck_managed_pipeline_writeback_target_kind",
        "target_kind",
        (*TARGETS, "quickbooks"),
    )
    op.add_column(
        "managed_pipeline_writeback_effects",
        sa.Column("result", JSONB(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_table("connector_writeback_receipts")
    _constraint(
        "ontology_operation_type_definitions",
        "ck_ontology_operation_type_adapter",
        "execution_adapter",
        ADAPTERS,
    )
    op.drop_column("managed_pipeline_writeback_effects", "result")
    _constraint(
        "managed_pipeline_writeback_effects",
        "ck_managed_pipeline_writeback_target_kind",
        "target_kind",
        TARGETS,
    )
    _constraint("managed_pipeline_nodes", "ck_managed_pipeline_node_type", "node_type", NODE_TYPES)
