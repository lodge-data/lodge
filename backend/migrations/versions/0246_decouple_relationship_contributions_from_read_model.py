"""Decouple relationship contributions from canonical read-model rows.

Revision ID: 0246
Revises: 0245
Create Date: 2026-06-02
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0246"
down_revision: Union[str, None] = "0245"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "ontology_relationship_contributions"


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


def _create_index_once(name: str, table: str, columns: list[str]) -> None:
    if not _index_exists(table, name):
        op.create_index(name, table, columns)


def _create_foreign_key_once(
    name: str,
    source_table: str,
    referent_table: str,
    local_cols: list[str],
    remote_cols: list[str],
    *,
    ondelete: str,
) -> None:
    if not _has_table(source_table):
        return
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
    if not _has_table(TABLE):
        return

    for column in ("from_entity_id", "to_entity_id", "relationship_id"):
        _drop_foreign_keys_for_column(TABLE, column)

    for name in (
        "ix_ontology_relationship_contributions_from_entity_id",
        "ix_ontology_relationship_contributions_to_entity_id",
    ):
        _drop_index_if_exists(name, TABLE)


def downgrade() -> None:
    if not _has_table(TABLE):
        return

    _create_index_once(
        "ix_ontology_relationship_contributions_from_entity_id",
        TABLE,
        ["from_entity_id"],
    )
    _create_index_once(
        "ix_ontology_relationship_contributions_to_entity_id",
        TABLE,
        ["to_entity_id"],
    )
    _create_foreign_key_once(
        "ontology_relationship_contributions_from_entity_id_fkey",
        TABLE,
        "entities",
        ["from_entity_id"],
        ["id"],
        ondelete="SET NULL",
    )
    _create_foreign_key_once(
        "ontology_relationship_contributions_to_entity_id_fkey",
        TABLE,
        "entities",
        ["to_entity_id"],
        ["id"],
        ondelete="SET NULL",
    )
    _create_foreign_key_once(
        "ontology_relationship_contributions_relationship_id_fkey",
        TABLE,
        "entity_relationships",
        ["relationship_id"],
        ["id"],
        ondelete="CASCADE",
    )
