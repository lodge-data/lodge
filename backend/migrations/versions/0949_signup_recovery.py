"""Remember failed signup credit grants until the scheduled sweep repairs them."""

from alembic import op

revision = "0949_signup_recovery"
down_revision = "0948_access_waiting_records"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""ALTER TABLE self_serve_signups
        ADD COLUMN credit_grant_error text,
        ADD COLUMN credit_alerted boolean NOT NULL DEFAULT false""")
    op.execute("""CREATE INDEX ix_signup_recovery ON self_serve_signups (updated_at)
        WHERE credit_grant_error IS NOT NULL OR status = 'card_pending'""")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""ALTER TABLE self_serve_signups
        DROP COLUMN credit_grant_error, DROP COLUMN credit_alerted""")
