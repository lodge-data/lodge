"""Bound deferred relationship-index work paid by interactive graph reads."""

from alembic import op
from sqlalchemy import text

revision = "0876_relationship_index_latency"
down_revision = "0875_entity_scope_statistics"
branch_labels = None
depends_on = None

_INDEXES = (
    "ix_tabular_relationship_bundle_incoming_base",
    "ix_tabular_relationship_bundle_incoming_branch",
    "ix_tabular_relationship_bundle_relationship_ids",
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute("SET LOCAL statement_timeout = '60s'")
    for name in _INDEXES:
        op.execute(f"ALTER INDEX public.{name} SET (gin_pending_list_limit = 64)")
        op.get_bind().execute(
            text("SELECT gin_clean_pending_list(CAST(:name AS regclass))"),
            {"name": "public." + name},
        )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    for name in _INDEXES:
        op.execute(f"ALTER INDEX public.{name} RESET (gin_pending_list_limit)")
