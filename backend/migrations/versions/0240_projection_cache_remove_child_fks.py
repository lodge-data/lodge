"""Remove foreign keys from projection cache child rows.

Revision ID: 0240
Revises: 0239
Create Date: 2026-06-01 12:15:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0240"
down_revision: Union[str, None] = "0239"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(table: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(table)


def _foreign_key_names_for_column(table: str, column: str) -> tuple[str, ...]:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return ()
    return tuple(
        fk["name"]
        for fk in inspector.get_foreign_keys(table)
        if column in fk.get("constrained_columns", ())
    )


def _index_exists(table: str, name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return False
    return name in {idx["name"] for idx in inspector.get_indexes(table)}


def _drop_foreign_keys_for_column(table: str, column: str) -> None:
    for name in _foreign_key_names_for_column(table, column):
        op.drop_constraint(name, table, type_="foreignkey")


def _drop_index_if_exists(name: str, table: str) -> None:
    if _index_exists(table, name):
        op.drop_index(name, table_name=table)


def _create_index_once(
    name: str,
    table: str,
    columns: list[str],
    *,
    unique: bool = False,
) -> None:
    if not _index_exists(table, name):
        op.create_index(name, table, columns, unique=unique)


def _create_foreign_key_once(
    name: str,
    source_table: str,
    referent_table: str,
    local_cols: list[str],
    remote_cols: list[str],
    *,
    ondelete: str,
) -> None:
    existing = {fk["name"] for fk in sa.inspect(op.get_bind()).get_foreign_keys(source_table)}
    if name not in existing:
        op.create_foreign_key(
            name,
            source_table,
            referent_table,
            local_cols,
            remote_cols,
            ondelete=ondelete,
        )


def upgrade() -> None:
    for table, columns in (
        (
            "network_graph_projection_nodes",
            ("projection_id", "project_id", "entity_id"),
        ),
        (
            "network_graph_projection_edges",
            ("projection_id", "project_id", "relationship_id", "from_entity_id", "to_entity_id"),
        ),
    ):
        if not _has_table(table):
            continue
        for column in columns:
            _drop_foreign_keys_for_column(table, column)

    for index_name, table in (
        ("ix_network_graph_projection_nodes_entity_id", "network_graph_projection_nodes"),
        ("ix_network_graph_projection_nodes_project_entity", "network_graph_projection_nodes"),
        ("ix_network_graph_projection_nodes_project_id", "network_graph_projection_nodes"),
        ("ix_network_graph_projection_nodes_projection_id", "network_graph_projection_nodes"),
        ("ix_network_graph_projection_nodes_tenant_id", "network_graph_projection_nodes"),
        ("ix_network_graph_projection_edges_projection_id", "network_graph_projection_edges"),
        ("ix_network_graph_projection_edges_relationship_id", "network_graph_projection_edges"),
        ("ix_network_graph_projection_edges_tenant_id", "network_graph_projection_edges"),
    ):
        _drop_index_if_exists(index_name, table)


def downgrade() -> None:
    if _has_table("network_graph_projection_nodes"):
        _create_index_once(
            "ix_network_graph_projection_nodes_entity_id",
            "network_graph_projection_nodes",
            ["entity_id"],
        )
        _create_index_once(
            "ix_network_graph_projection_nodes_project_entity",
            "network_graph_projection_nodes",
            ["project_id", "entity_id"],
        )
        _create_index_once(
            "ix_network_graph_projection_nodes_project_id",
            "network_graph_projection_nodes",
            ["project_id"],
        )
        _create_index_once(
            "ix_network_graph_projection_nodes_projection_id",
            "network_graph_projection_nodes",
            ["projection_id"],
        )
        _create_index_once(
            "ix_network_graph_projection_nodes_tenant_id",
            "network_graph_projection_nodes",
            ["tenant_id"],
        )
        _create_foreign_key_once(
            "network_graph_projection_nodes_projection_id_fkey",
            "network_graph_projection_nodes",
            "network_graph_projections",
            ["projection_id"],
            ["id"],
            ondelete="CASCADE",
        )
        _create_foreign_key_once(
            "network_graph_projection_nodes_project_id_fkey",
            "network_graph_projection_nodes",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="CASCADE",
        )
        _create_foreign_key_once(
            "network_graph_projection_nodes_entity_id_fkey",
            "network_graph_projection_nodes",
            "entities",
            ["entity_id"],
            ["id"],
            ondelete="CASCADE",
        )
    if _has_table("network_graph_projection_edges"):
        _create_index_once(
            "ix_network_graph_projection_edges_projection_id",
            "network_graph_projection_edges",
            ["projection_id"],
        )
        _create_index_once(
            "ix_network_graph_projection_edges_relationship_id",
            "network_graph_projection_edges",
            ["relationship_id"],
        )
        _create_index_once(
            "ix_network_graph_projection_edges_tenant_id",
            "network_graph_projection_edges",
            ["tenant_id"],
        )
        _create_foreign_key_once(
            "network_graph_projection_edges_projection_id_fkey",
            "network_graph_projection_edges",
            "network_graph_projections",
            ["projection_id"],
            ["id"],
            ondelete="CASCADE",
        )
        _create_foreign_key_once(
            "network_graph_projection_edges_project_id_fkey",
            "network_graph_projection_edges",
            "projects",
            ["project_id"],
            ["id"],
            ondelete="CASCADE",
        )
        _create_foreign_key_once(
            "network_graph_projection_edges_relationship_id_fkey",
            "network_graph_projection_edges",
            "entity_relationships",
            ["relationship_id"],
            ["id"],
            ondelete="CASCADE",
        )
        _create_foreign_key_once(
            "network_graph_projection_edges_from_entity_id_fkey",
            "network_graph_projection_edges",
            "entities",
            ["from_entity_id"],
            ["id"],
            ondelete="CASCADE",
        )
        _create_foreign_key_once(
            "network_graph_projection_edges_to_entity_id_fkey",
            "network_graph_projection_edges",
            "entities",
            ["to_entity_id"],
            ["id"],
            ondelete="CASCADE",
        )
