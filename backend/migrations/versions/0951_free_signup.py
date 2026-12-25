"""Signup no longer goes through Stripe Checkout: drop the card-step state.

Opening the verification link (or a Google or Microsoft sign-in) now creates
the Free organization at once, so the Checkout session ids, the signup's
Stripe customer, the card fingerprint, the one-trial-per-card flag, the
return-page cookie hash and the stored password-setup link go. The billing
interval stays: a signup from the pricing page still names how its paid plan
is billed (``0952_growth_trial``). A request left waiting for a card
(``card_pending``) already proved its mailbox, so it becomes ``verified``: an
operator can still accept it, or the person can sign up again and finish on
their own.

``setup_email_sent_at`` becomes ``welcome_email_sent_at``, the Free
organization's one welcome email. Every organization provisioned before this
migration is marked as welcomed, so the new sweep never writes to them.

Revision ID: 0951_free_signup
Revises: 0950_free_plan
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0951_free_signup"
down_revision = "0950_free_plan"
branch_labels = None
depends_on = None


def _rename(old: str, new: str) -> str:
    """Rename a column once; a re-run after a failed deploy finds it renamed and skips."""
    return f"""DO $$ BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'self_serve_signups' AND column_name = '{old}'
    ) THEN
        ALTER TABLE self_serve_signups RENAME COLUMN {old} TO {new};
    END IF;
END $$"""


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "UPDATE self_serve_signups SET status = 'verified' WHERE status = 'card_pending'",
            "DROP INDEX IF EXISTS ix_signup_recovery",
            "DROP INDEX IF EXISTS uq_self_serve_signups_checkout_session",
            "DROP INDEX IF EXISTS ix_self_serve_signups_card_fingerprint",
            "DROP INDEX IF EXISTS ix_self_serve_signups_welcome_unsent",
            "ALTER TABLE self_serve_signups "
            "DROP COLUMN IF EXISTS stripe_customer_id, "
            "DROP COLUMN IF EXISTS open_checkout_session_id, "
            "DROP COLUMN IF EXISTS checkout_session_id, "
            "DROP COLUMN IF EXISTS card_fingerprint, "
            "DROP COLUMN IF EXISTS trial_granted, "
            "DROP COLUMN IF EXISTS return_secret_hash, "
            "DROP COLUMN IF EXISTS setup_link_ciphertext",
            _rename("setup_email_sent_at", "welcome_email_sent_at"),
            "UPDATE self_serve_signups SET welcome_email_sent_at = clock_timestamp() "
            "WHERE status = 'provisioned' AND welcome_email_sent_at IS NULL",
            "CREATE INDEX IF NOT EXISTS ix_signup_recovery ON self_serve_signups (updated_at) "
            "WHERE credit_grant_error IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS ix_self_serve_signups_welcome_unsent "
            "ON self_serve_signups (updated_at) "
            "WHERE status = 'provisioned' AND accepted_at IS NULL "
            "AND welcome_email_sent_at IS NULL",
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "DROP INDEX IF EXISTS ix_self_serve_signups_welcome_unsent",
            "DROP INDEX IF EXISTS ix_signup_recovery",
            _rename("welcome_email_sent_at", "setup_email_sent_at"),
            "ALTER TABLE self_serve_signups "
            "ADD COLUMN IF NOT EXISTS billing_interval varchar(8), "
            "ADD COLUMN IF NOT EXISTS stripe_customer_id varchar(255), "
            "ADD COLUMN IF NOT EXISTS open_checkout_session_id varchar(255), "
            "ADD COLUMN IF NOT EXISTS checkout_session_id varchar(255), "
            "ADD COLUMN IF NOT EXISTS card_fingerprint varchar(64), "
            "ADD COLUMN IF NOT EXISTS trial_granted boolean, "
            "ADD COLUMN IF NOT EXISTS return_secret_hash varchar(64), "
            "ADD COLUMN IF NOT EXISTS setup_link_ciphertext text, "
            "DROP CONSTRAINT IF EXISTS ck_self_serve_signups_billing_interval, "
            "ADD CONSTRAINT ck_self_serve_signups_billing_interval "
            "CHECK (billing_interval IS NULL OR billing_interval IN ('month', 'year'))",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_self_serve_signups_checkout_session "
            "ON self_serve_signups (checkout_session_id) WHERE checkout_session_id IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS ix_self_serve_signups_card_fingerprint "
            "ON self_serve_signups (card_fingerprint) WHERE card_fingerprint IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS ix_self_serve_signups_welcome_unsent "
            "ON self_serve_signups (updated_at) "
            "WHERE setup_link_ciphertext IS NOT NULL AND setup_email_sent_at IS NULL",
            "CREATE INDEX IF NOT EXISTS ix_signup_recovery ON self_serve_signups (updated_at) "
            "WHERE credit_grant_error IS NOT NULL OR status = 'card_pending'",
        ],
    )
