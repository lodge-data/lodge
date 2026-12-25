"""Index field requirements used by access-controlled content reads."""

from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0793"
down_revision = "0792"
branch_labels = None
depends_on = None

_INDEX = "ix_access_contributions_field_target"
_TABLE = "access_requirement_contributions"
_SQL = Path(__file__).parents[1] / "sql"


def upgrade() -> None:
    # Field checks run for each visible content row. Whole-asset requirements
    # do not participate, so exclude them from this lookup and its write cost.
    with op.get_context().autocommit_block():
        op.create_index(
            _INDEX,
            _TABLE,
            ["target_kind", "target_id"],
            postgresql_where=sa.text("property_name IS NOT NULL"),
            postgresql_concurrently=True,
            if_not_exists=True,
        )
    op.execute((_SQL / "0793_hidden_fields_fast.sql").read_text())


def downgrade() -> None:
    op.execute((_SQL / "0793_hidden_fields_restore.sql").read_text())
    with op.get_context().autocommit_block():
        op.drop_index(_INDEX, table_name=_TABLE, postgresql_concurrently=True, if_exists=True)
