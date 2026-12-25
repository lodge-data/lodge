"""Index normalized sources for bounded, resumable cache paging.

Revision ID: 0551
Revises: 0550
"""

import sqlalchemy as sa
from alembic import op

revision = "0551"
down_revision = "0550"
branch_labels = None
depends_on = None

_TABLE = "entity_timeseries_source_refs"
_OLD = "ix_entity_ts_source_refs_mapping"
_NEW = "ix_entity_ts_source_refs_mapping_branch_id"


def _replace_index(create, columns, remove, table=_TABLE):
    with op.get_context().autocommit_block():
        valid = (
            op.get_bind()
            .execute(
                sa.text("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(:name)"),
                {"name": create},
            )
            .scalar_one_or_none()
        )
        if valid is False:
            op.execute(f"DROP INDEX CONCURRENTLY {create}")
        op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {create} ON {table} ({columns})")
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {remove}")


def upgrade():
    _replace_index(_NEW, "mapping_id, project_branch_id, id", _OLD)
    _replace_index(
        "ix_entity_ts_refs_mapping_branch_property_id",
        "mapping_id, project_branch_id, property_name, id",
        "ix_entity_ts_refs_mapping_property",
        "entity_timeseries_property_refs",
    )


def downgrade():
    _replace_index(_OLD, "mapping_id", _NEW)
    _replace_index(
        "ix_entity_ts_refs_mapping_property",
        "mapping_id, property_name",
        "ix_entity_ts_refs_mapping_branch_property_id",
        "entity_timeseries_property_refs",
    )
