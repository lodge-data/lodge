"""durable worker queue for graph artifact variants

Revision ID: 0527
Revises: 0526
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0527"
down_revision = "0526"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "network_graph_artifact_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("projection_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("projection_signature", sa.String(length=128), nullable=False),
        sa.Column("dedupe_key", sa.String(length=512), nullable=False),
        sa.Column("scope_key", sa.String(length=128), nullable=False),
        sa.Column("request_kind", sa.String(length=32), nullable=False),
        sa.Column("token_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("variant", sa.String(length=16), nullable=False),
        sa.Column("include_labels", sa.Boolean(), nullable=False),
        sa.Column("color_property", sa.String(length=256), nullable=True),
        sa.Column("space", sa.String(length=16), nullable=False),
        sa.Column("max_nodes", sa.Integer(), nullable=True),
        sa.Column("max_edges", sa.Integer(), nullable=True),
        sa.Column("bbox_json", postgresql.JSONB(), nullable=True),
        sa.Column("filters_json", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("stage", sa.String(length=64), nullable=False),
        sa.Column("rows_processed", sa.BigInteger(), nullable=False),
        sa.Column("rows_total", sa.BigInteger(), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("blob_key", sa.String(length=1024), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("byte_size", sa.BigInteger(), nullable=True),
        sa.Column("node_count", sa.BigInteger(), nullable=True),
        sa.Column("edge_count", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["projection_id"], ["network_graph_projections.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["token_id"], ["asset_embed_tokens.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "dedupe_key",
            "scope_key",
            name="uq_network_graph_artifact_request",
        ),
    )
    op.create_index(
        "ix_network_graph_artifact_requests_tenant_id",
        "network_graph_artifact_requests",
        ["tenant_id"],
    )
    op.create_index(
        "ix_network_graph_artifact_requests_project_branch_id",
        "network_graph_artifact_requests",
        ["project_branch_id"],
    )
    op.create_index(
        "ix_network_graph_artifact_requests_project_id",
        "network_graph_artifact_requests",
        ["project_id"],
    )
    op.create_index(
        "ix_network_graph_artifact_requests_projection_id",
        "network_graph_artifact_requests",
        ["projection_id"],
    )
    op.create_index(
        "ix_network_graph_artifact_requests_token_id",
        "network_graph_artifact_requests",
        ["token_id"],
    )
    op.create_index(
        "ix_network_graph_artifact_requests_status",
        "network_graph_artifact_requests",
        ["status"],
    )
    op.create_index(
        "ix_network_graph_artifact_requests_cancel_requested_at",
        "network_graph_artifact_requests",
        ["cancel_requested_at"],
    )


def downgrade() -> None:
    op.drop_table("network_graph_artifact_requests")
