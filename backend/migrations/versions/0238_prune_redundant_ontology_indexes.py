"""Prune redundant high-cardinality ontology indexes.

Revision ID: 0238
Revises: 0237
Create Date: 2026-05-31 18:30:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0238"
down_revision: Union[str, None] = "0237"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _index_exists(table: str, name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return name in {idx["name"] for idx in inspector.get_indexes(table)}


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


def upgrade() -> None:
    for index_name in (
        "ix_ontology_relationship_contrib_relationship",
        "ix_ontology_relationship_contrib_endpoints",
        "ix_ontology_relationship_contributions_source_asset_kind",
        "ix_ontology_relationship_contributions_source_asset_id",
        "ix_ontology_relationship_contributions_projection_run_id",
        "ix_network_graph_projection_edges_project_id",
        "ix_network_graph_projection_edges_projection_source_target",
    ):
        table_name = (
            "network_graph_projection_edges"
            if index_name.startswith("ix_network_graph_projection_edges")
            else "ontology_relationship_contributions"
        )
        _drop_index_if_exists(index_name, table_name)


def downgrade() -> None:
    _create_index_once(
        "ix_ontology_relationship_contrib_relationship",
        "ontology_relationship_contributions",
        ["tenant_id", "relationship_id"],
    )
    _create_index_once(
        "ix_ontology_relationship_contrib_endpoints",
        "ontology_relationship_contributions",
        ["tenant_id", "from_entity_id", "to_entity_id"],
    )
    _create_index_once(
        "ix_ontology_relationship_contributions_source_asset_kind",
        "ontology_relationship_contributions",
        ["source_asset_kind"],
    )
    _create_index_once(
        "ix_ontology_relationship_contributions_source_asset_id",
        "ontology_relationship_contributions",
        ["source_asset_id"],
    )
    _create_index_once(
        "ix_ontology_relationship_contributions_projection_run_id",
        "ontology_relationship_contributions",
        ["projection_run_id"],
    )
    _create_index_once(
        "ix_network_graph_projection_edges_project_id",
        "network_graph_projection_edges",
        ["project_id"],
    )
    _create_index_once(
        "ix_network_graph_projection_edges_projection_source_target",
        "network_graph_projection_edges",
        ["projection_id", "from_entity_id", "to_entity_id"],
    )
