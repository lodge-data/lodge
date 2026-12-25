"""Issuer-verified authentication assertions across the runtime DB boundary."""

from pathlib import Path

from alembic import op

from backend.core.db.auth_assertions import provision_auth_assertion_key

revision = "0695"
down_revision = "0694"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).parents[1] / "sql" / "0695_auth_claim_assertions.sql").read_text())
    provision_auth_assertion_key(op.get_bind())


def downgrade() -> None:
    op.execute("DROP FUNCTION lodge_record_verified_auth_claims(text, text)")
    op.execute("DROP FUNCTION lodge_private.verify_auth_assertion(text, text, text)")
    op.execute("DROP TABLE lodge_private.auth_claim_receipts")
    op.execute("DROP TABLE lodge_private.auth_assertion_key")
