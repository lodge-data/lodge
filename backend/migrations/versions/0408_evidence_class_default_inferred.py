"""Default an unknown edge to model-inferred rather than source-backed.

0404 created ``network_graph_projection_edges.evidence_class`` with a server
default of 1, reasoning that 1 was the conservative claim. It is the opposite.
0 means "a model asserted this"; 1 means "there is a cell, a document or a
review record you can go look at". A writer that omits the column has produced
no such record, so defaulting to 1 states corroboration that nothing backs.

On a map of physical dependencies that is the error that gets acted on: an
analyst filters to source-backed links precisely to stop reasoning about
inferences, and a row that drifted into the class through a default is
invisible to that filter.

Existing rows are untouched. Every one of them was written by the materializer
with an explicit value, or classified by 0404's own backfill against
``MODEL_INFERRED_PREDICATE_SQL``; rewriting them from this default would
discard that classification rather than correct it.

Revision ID: 0406
Revises: 0405
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0408"
down_revision = "0407"
branch_labels = None
depends_on = None

_EDGES = "network_graph_projection_edges"
_COLUMN = "evidence_class"


def upgrade() -> None:
    op.alter_column(
        _EDGES,
        _COLUMN,
        existing_type=sa.SmallInteger(),
        existing_nullable=False,
        server_default="0",
    )


def downgrade() -> None:
    op.alter_column(
        _EDGES,
        _COLUMN,
        existing_type=sa.SmallInteger(),
        existing_nullable=False,
        server_default="1",
    )
