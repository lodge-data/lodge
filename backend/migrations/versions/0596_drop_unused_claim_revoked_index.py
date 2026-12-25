"""Drop the identifier-claim ``revoked_at`` index that nothing reads.

``ix_entity_identifier_claims_revoked`` is a plain ``(revoked_at)`` btree from
migration 0223. It is never scanned. No reader
filters claims on ``revoked_at`` alone. Every active-claim reader uses
``revoked_at IS NULL`` together with ``project_id``, and the partial indexes
that lead with ``project_id`` serve those reads. Revocation writes set
``revoked_at``, so each one still paid for an entry in this tree.

Revision ID: 0596
Revises: 0595
"""

from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0596"
down_revision = "0595"
branch_labels = None
depends_on = None

_INDEX = "ix_entity_identifier_claims_revoked"
_TABLE = "entity_identifier_claims"


def upgrade() -> None:
    drop_index_concurrently(op, _INDEX)


def downgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name=_TABLE,
        columns=["revoked_at"],
        expected_fragments=(f".{_TABLE} using btree ", "(revoked_at)"),
        unexpected_fragments=("unique index", " where "),
    )
