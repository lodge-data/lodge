"""Valid-time interval on entity relationships.

Relationships gain nullable ``valid_from``/``valid_to`` (timestamptz): the
window when the fact held in the world. NULL is unbounded on that side, so
existing rows (both NULL) stay timeless and no backfill runs. Recorded time is
deliberately NOT added -- graph revisions and lineage already answer "what did
we know when".

Deliberately no index: every as-of predicate must also keep timeless rows
(``valid_from IS NULL OR ...``), so a partial index over interval-carrying
rows can never serve those queries, and the canonical readers drive off the
endpoint-id indexes anyway -- the interval is a residual filter. An index
shaped for a real access path can come with the surface that needs it.
``ADD COLUMN`` with no default is metadata-only, so this migration takes no
long lock on the table.

Revision ID: 0380
Revises: 0379
"""

import sqlalchemy as sa
from alembic import op

revision = "0380"
down_revision = "0379"
branch_labels = None
depends_on = None

_TABLE = "entity_relationships"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True))
    op.add_column(_TABLE, sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column(_TABLE, "valid_to")
    op.drop_column(_TABLE, "valid_from")
