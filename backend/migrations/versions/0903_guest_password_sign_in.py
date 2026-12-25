"""Guests sign in with their own password and authenticator code.

``guest_credentials`` holds one guest's bcrypt password hash, encrypted TOTP
secret and bcrypt-hashed recovery codes, plus the staged values of a change
not yet confirmed with a code. It is tenant scoped under row security and its
writes pass the guest-state guard, which learns three purposes:
``credential.enroll`` (the guest sets or changes them), ``credential.sign_in``
(a password sign-in counts failures, records the code step and opens a
session) and ``admin.credential`` (an administrator resets a guest's sign-in).
A session now records how it began, so a password reset can require a fresh
emailed-link sign-in.

Revision ID: 0903_guest_password_sign_in
Revises: 0902_operation_denial_fast_path
"""

from pathlib import Path

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0903_guest_password_sign_in"
down_revision = "0902_operation_denial_fast_path"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"
_GUARD = (_SQL / "0903_guest_password_sign_in.sql").read_text()
_PREVIOUS_GUARD = (_SQL / "0898_guest_session_extend.sql").read_text()


def upgrade() -> None:
    op.execute(
        "ALTER TABLE guest_sessions ADD COLUMN method text NOT NULL DEFAULT 'mailbox' "
        "CONSTRAINT ck_guest_sessions_method "
        "CHECK (method IN ('mailbox', 'identity_provider', 'password'))"
    )
    op.execute("""
        CREATE TABLE guest_credentials (
            id uuid PRIMARY KEY,
            tenant_id uuid,
            guest_id uuid NOT NULL REFERENCES guests(id) ON DELETE CASCADE,
            password_hash text,
            totp_secret_encrypted text,
            recovery_codes_hashed jsonb NOT NULL DEFAULT '[]'::jsonb,
            confirmed_at timestamptz,
            last_totp_step bigint,
            failed_attempts integer NOT NULL DEFAULT 0,
            locked_until timestamptz,
            pending_password_hash text,
            pending_totp_secret_encrypted text,
            pending_recovery_codes_hashed jsonb NOT NULL DEFAULT '[]'::jsonb,
            pending_expires_at timestamptz,
            pending_kind text CONSTRAINT ck_guest_credentials_pending_kind
                CHECK (pending_kind IS NULL OR pending_kind IN ('set', 'changed', 'reset')),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            CONSTRAINT uq_guest_credentials_guest_id UNIQUE (guest_id)
        );
        CREATE INDEX ix_guest_credentials_tenant_id ON guest_credentials(tenant_id);
    """)
    table = next(
        table for table in tenant_tables(op.get_bind()) if table.name == "guest_credentials"
    )
    for statement in install_statements(table):
        op.execute(statement)
    op.execute(
        "CREATE TRIGGER lodge_guest_state_write_guard "
        "BEFORE INSERT OR UPDATE OR DELETE ON public.guest_credentials "
        "FOR EACH ROW EXECUTE FUNCTION lodge_private.guard_guest_state()"
    )
    op.execute(_GUARD)


def downgrade() -> None:
    op.execute(_PREVIOUS_GUARD)
    op.execute("DROP TABLE guest_credentials")
    op.execute("ALTER TABLE guest_sessions DROP COLUMN method")
