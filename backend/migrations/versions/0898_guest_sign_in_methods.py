"""Guest sessions that stay alive while used, and Google-issued sign-in links.

A guest session is extended while it is in use, which is a write to
``guest_sessions`` the guest-state guard must authorize, so the guard learns the
``session.extend`` purpose. A sign-in link records how its holder proved the
address: ``mailbox`` for an emailed link, ``identity_provider`` for one issued
after Google vouched for the address.

Revision ID: 0898_guest_sign_in_methods
Revises: 0897_model_bundle_jobs
"""

from pathlib import Path

from alembic import op

revision = "0898_guest_sign_in_methods"
down_revision = "0897_model_bundle_jobs"
branch_labels = None
depends_on = None

_GUARD = (Path(__file__).parents[1] / "sql" / "0898_guest_session_extend.sql").read_text()
_EXTEND_PURPOSE = "        WHEN 'session.extend' THEN ARRAY['guest_sessions']\n"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE guest_sign_in_links ADD COLUMN method text NOT NULL DEFAULT 'mailbox' "
        "CONSTRAINT ck_guest_sign_in_links_method "
        "CHECK (method IN ('mailbox', 'identity_provider'))"
    )
    op.execute(_GUARD)


def downgrade() -> None:
    op.execute(_GUARD.replace(_EXTEND_PURPOSE, ""))
    op.execute("ALTER TABLE guest_sign_in_links DROP COLUMN method")
