"""Make network graph projections project-scoped only.

Revision ID: 0239
Revises: 0238
Create Date: 2026-06-01 00:45:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0239"
down_revision: Union[str, None] = "0238"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(table: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(table)


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return False
    return column in {col["name"] for col in inspector.get_columns(table)}


def _index_exists(table: str, name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return False
    return name in {idx["name"] for idx in inspector.get_indexes(table)}


def _foreign_key_names_for_column(table: str, column: str) -> tuple[str, ...]:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return ()
    return tuple(
        fk["name"]
        for fk in inspector.get_foreign_keys(table)
        if column in fk.get("constrained_columns", ())
    )


def _drop_index_if_exists(name: str, table: str) -> None:
    if _index_exists(table, name):
        op.drop_index(name, table_name=table)


def _drop_foreign_keys_for_column(table: str, column: str) -> None:
    for name in _foreign_key_names_for_column(table, column):
        op.drop_constraint(name, table, type_="foreignkey")


def _drop_column_if_exists(table: str, column: str) -> None:
    if _has_column(table, column):
        _drop_foreign_keys_for_column(table, column)
        op.drop_column(table, column)


def _create_index_once(name: str, table: str, columns: list[str]) -> None:
    if not _index_exists(table, name):
        op.create_index(name, table, columns)


def upgrade() -> None:
    table = "network_graph_projections"
    if not _has_table(table):
        return
    _drop_index_if_exists("ix_network_graph_projections_source_projection_run_id", table)
    _drop_index_if_exists("ix_network_graph_projections_source_materialization_id", table)
    _drop_column_if_exists(table, "source_projection_run_id")
    _drop_column_if_exists(table, "source_materialization_id")


def downgrade() -> None:
    table = "network_graph_projections"
    if not _has_table(table):
        return
    if not _has_column(table, "source_projection_run_id"):
        op.add_column(
            table,
            sa.Column("source_projection_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key(
            "network_graph_projections_source_projection_run_id_fkey",
            table,
            "ontology_projection_runs",
            ["source_projection_run_id"],
            ["id"],
            ondelete="SET NULL",
        )
    if not _has_column(table, "source_materialization_id"):
        op.add_column(
            table,
            sa.Column("source_materialization_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key(
            "network_graph_projections_source_materialization_id_fkey",
            table,
            "asset_materializations",
            ["source_materialization_id"],
            ["id"],
            ondelete="SET NULL",
        )
    _create_index_once(
        "ix_network_graph_projections_source_projection_run_id",
        table,
        ["source_projection_run_id"],
    )
    _create_index_once(
        "ix_network_graph_projections_source_materialization_id",
        table,
        ["source_materialization_id"],
    )
