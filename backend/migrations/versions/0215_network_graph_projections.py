"""Persist network graph projections.

Revision ID: 0215
Revises: 0214
Create Date: 2026-05-20 12:00:00.000000

Adds a row-oriented read model for ontology graph rendering. Projection
metadata is one row per project, while node and edge projection details
are stored in child tables keyed by ``lod_rank`` so the graph API can
load a bounded render window without deserializing a project-sized JSON
blob.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0215"
down_revision: Union[str, None] = "0214"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    return sa.inspect(bind).has_table(table)


def _index_exists(table: str, name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return name in {idx["name"] for idx in inspector.get_indexes(table)}


def _create_index_once(name: str, table: str, columns: list[str], *, unique: bool = False) -> None:
    if not _index_exists(table, name):
        op.create_index(name, table, columns, unique=unique)


def upgrade() -> None:
    if not _has_table("network_graph_projections"):
        op.create_table(
            "network_graph_projections",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column(
                "project_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "source_projection_run_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("ontology_projection_runs.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "source_materialization_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("asset_materializations.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("graph_signature", sa.String(length=128), nullable=False),
            sa.Column("layout_algorithm", sa.String(length=80), nullable=False),
            sa.Column("node_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("edge_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("community_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column(
                "metadata_json",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
                server_default=sa.text("'{}'::jsonb"),
            ),
        )

    for name, columns in (
        ("ix_network_graph_projections_tenant_id", ["tenant_id"]),
        ("ix_network_graph_projections_project_id", ["project_id"]),
        ("ix_network_graph_projections_source_projection_run_id", ["source_projection_run_id"]),
        ("ix_network_graph_projections_source_materialization_id", ["source_materialization_id"]),
        ("ix_network_graph_projections_graph_signature", ["graph_signature"]),
        (
            "ix_network_graph_projections_tenant_project_updated",
            ["tenant_id", "project_id", "updated_at"],
        ),
    ):
        _create_index_once(name, "network_graph_projections", columns)

    if not _has_table("network_graph_projection_nodes"):
        op.create_table(
            "network_graph_projection_nodes",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column(
                "projection_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("network_graph_projections.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "project_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "entity_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("entities.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("x", sa.Float(), nullable=False),
            sa.Column("y", sa.Float(), nullable=False),
            sa.Column("degree", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("pagerank", sa.Float(), nullable=False, server_default="0"),
            sa.Column("betweenness", sa.Float(), nullable=False, server_default="0"),
            sa.Column("community", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("lod_rank", sa.Integer(), nullable=False),
        )

    for name, columns, unique in (
        ("ix_network_graph_projection_nodes_tenant_id", ["tenant_id"], False),
        ("ix_network_graph_projection_nodes_projection_id", ["projection_id"], False),
        ("ix_network_graph_projection_nodes_project_id", ["project_id"], False),
        ("ix_network_graph_projection_nodes_entity_id", ["entity_id"], False),
        (
            "uq_network_graph_projection_nodes_projection_entity",
            ["projection_id", "entity_id"],
            True,
        ),
        (
            "ix_network_graph_projection_nodes_projection_lod",
            ["projection_id", "lod_rank"],
            False,
        ),
        (
            "ix_network_graph_projection_nodes_project_entity",
            ["project_id", "entity_id"],
            False,
        ),
    ):
        _create_index_once(name, "network_graph_projection_nodes", columns, unique=unique)

    if not _has_table("network_graph_projection_edges"):
        op.create_table(
            "network_graph_projection_edges",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column(
                "projection_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("network_graph_projections.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "project_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "relationship_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("entity_relationships.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "from_entity_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("entities.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "to_entity_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("entities.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("relationship_type", sa.String(length=64), nullable=False),
            sa.Column("lod_rank", sa.Integer(), nullable=False),
            sa.Column("source_community", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("target_community", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("intra_community", sa.Boolean(), nullable=False, server_default=sa.false()),
        )

    for name, columns, unique in (
        ("ix_network_graph_projection_edges_tenant_id", ["tenant_id"], False),
        ("ix_network_graph_projection_edges_projection_id", ["projection_id"], False),
        ("ix_network_graph_projection_edges_project_id", ["project_id"], False),
        ("ix_network_graph_projection_edges_relationship_id", ["relationship_id"], False),
        (
            "uq_network_graph_projection_edges_projection_relationship",
            ["projection_id", "relationship_id"],
            True,
        ),
        (
            "ix_network_graph_projection_edges_projection_lod",
            ["projection_id", "lod_rank"],
            False,
        ),
        (
            "ix_network_graph_projection_edges_projection_source_target",
            ["projection_id", "from_entity_id", "to_entity_id"],
            False,
        ),
    ):
        _create_index_once(name, "network_graph_projection_edges", columns, unique=unique)


def downgrade() -> None:
    if _has_table("network_graph_projection_edges"):
        op.drop_table("network_graph_projection_edges")
    if _has_table("network_graph_projection_nodes"):
        op.drop_table("network_graph_projection_nodes")
    if _has_table("network_graph_projections"):
        op.drop_table("network_graph_projections")
