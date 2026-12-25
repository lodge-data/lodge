"""Repair the entity-document contribution uniques on databases already past 0393.

Revision ID: 0397
Revises: 0396

``entity_document_contributions`` holds two mutually exclusive row shapes in
one table: an entity contribution leaves ``relationship_id`` NULL, and a
relationship contribution leaves ``entity_id`` NULL. 0393 originally rebuilt
both uniques with ``NULLS NOT DISTINCT``, which makes every row of the *other*
shape for a document collide -- so a document may hold only one entity
contribution and only one relationship contribution. On a real corpus that is
thousands of rows of provenance, and the upgrade either fails outright or, if
someone deduplicates to get past it, destroys the evidence trail.

0393 now creates partial indexes instead. This migration brings databases that
already ran the original version onto the same shape. It is written to be a
no-op where 0393 already did the right thing, because both states exist in the
wild: an environment migrated before the fix carries the constraints, one
migrated after carries the indexes.

No data is touched. If a database somehow holds rows that the *correct* index
would reject -- two contributions of the same entity from the same document on
the same branch -- index creation fails loudly rather than deleting anything,
which is the right outcome: that is a genuine duplicate worth looking at.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0397"
down_revision = "0396"
branch_labels = None
depends_on = None

_TARGETS = (
    ("uq_entity_doc_contrib_entity", "entity_id"),
    ("uq_entity_doc_contrib_relationship", "relationship_id"),
)

_TABLE = "entity_document_contributions"


def upgrade() -> None:
    connection = op.get_bind()
    for name, column in _TARGETS:
        # A constraint and an index of the same name cannot coexist, and which
        # one is present depends on when this database ran 0393.
        is_constraint = connection.execute(
            sa.text(
                # CAST(...) rather than ``::regclass``, whose colons collide
                # with bound-parameter syntax.
                "SELECT 1 FROM pg_constraint WHERE conname = :name "
                "AND conrelid = CAST(:table AS regclass) AND contype = 'u'"
            ),
            {"name": name, "table": _TABLE},
        ).scalar()
        if is_constraint:
            op.drop_constraint(name, _TABLE, type_="unique")
        else:
            already_partial = connection.execute(
                sa.text(
                    "SELECT indpred IS NOT NULL FROM pg_index "
                    "JOIN pg_class ON pg_class.oid = pg_index.indexrelid "
                    "WHERE pg_class.relname = :name"
                ),
                {"name": name},
            ).scalar()
            if already_partial:
                # 0393 ran after the fix; nothing to repair.
                continue
            op.drop_index(name, table_name=_TABLE)

        op.create_index(
            name,
            _TABLE,
            ["tenant_id", "simulation_environment_id", "document_id", column],
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=sa.text(f"{column} IS NOT NULL"),
        )


def downgrade() -> None:
    # Back to the whole-table unique. Deliberately not restoring the
    # NULLS NOT DISTINCT variant: it cannot hold on any database carrying more
    # than one contribution of either shape per document, so recreating it
    # would leave the downgrade unable to complete.
    for name, column in _TARGETS:
        op.drop_index(name, table_name=_TABLE)
        op.create_unique_constraint(
            name,
            _TABLE,
            ["tenant_id", "simulation_environment_id", "document_id", column],
        )
