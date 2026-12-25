"""Keep the quoted passage behind a document-backed property value.

``ontology_property_provenance`` gains two nullable columns. ``quote`` holds
the exact passage a writer cited for the value, and ``quote_verification``
holds the verifier's result for that passage on the cited page (status, match
offsets and element ids, and when it was checked). Rows written by every other
path leave both NULL, so no existing row changes.

Both are metadata-only column additions. Each runs in its own short
transaction and retries on lock timeout, because the table takes writes from
every materialization.

Revision ID: 0849_property_quote_evidence
Revises: 0848_inbound_link_indexes
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0849_property_quote_evidence"
down_revision = "0848_inbound_link_indexes"
branch_labels = None
depends_on = None

_TABLE = "ontology_property_provenance"


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            f"ALTER TABLE {_TABLE} ADD COLUMN IF NOT EXISTS quote text, "
            "ADD COLUMN IF NOT EXISTS quote_verification jsonb",
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            f"ALTER TABLE {_TABLE} DROP COLUMN IF EXISTS quote_verification, "
            "DROP COLUMN IF EXISTS quote",
        ],
    )
