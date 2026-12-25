"""Allow video_annotations managed pipeline nodes.

Revision ID: 0666
Revises: 0665
"""

from alembic import op

revision = "0666"
down_revision = "0665"
branch_labels = None
depends_on = None

# The node types 0597 allowed, in its order. Frozen here on purpose: a
# migration must not read the live enum, which moves on without it.
_PRIOR_NODE_TYPES = (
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
    "quickbooks_writeback",
)


def _recreate_node_type_check(node_types: tuple[str, ...]) -> None:
    # NOT VALID so rows from retired node types stay grandfathered; the
    # constraint gates new writes only (see 0479 and the architecture
    # contract test). The lock timeout keeps a busy pipeline table from
    # queueing every reader behind this ALTER.
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.drop_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        type_="check",
    )
    allowed = ",".join(f"'{node_type}'" for node_type in node_types)
    op.execute(
        "ALTER TABLE managed_pipeline_nodes "
        "ADD CONSTRAINT ck_managed_pipeline_node_type "
        f"CHECK (node_type IN ({allowed})) NOT VALID"
    )


def upgrade() -> None:
    _recreate_node_type_check((*_PRIOR_NODE_TYPES, "video_annotations"))


def downgrade() -> None:
    _recreate_node_type_check(_PRIOR_NODE_TYPES)
