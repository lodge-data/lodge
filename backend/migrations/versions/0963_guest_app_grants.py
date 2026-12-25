"""Guests open only the apps they were granted.

Until now an invited guest could sign in to every ``guest_link`` app of their
tenant: the invitation chose which app's email they got, not which apps they
could open. ``guest_app_grants`` records each app a guest may sign in to.
Sign-in links, password and Google sign-in, and every session request require
the grant, and the guest's Apps page lists exactly the granted apps.

Existing guests keep every app they were already sent a sign-in link for or
signed in to, so no one loses an app they use. The table is tenant scoped under
row security and its writes pass the guest-state guard, which learns the
``admin.app_grant`` purpose (grant an app, or remove it and end the guest's
sessions on it).

Revision ID: 0963_guest_app_grants
Revises: 0962_source_writeback_queue
"""

from pathlib import Path

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0963_guest_app_grants"
down_revision = "0962_source_writeback_queue"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"
_GUARD = (_SQL / "0963_guest_app_grants.sql").read_text()
_PREVIOUS_AUTHORIZE = (_SQL / "0903_guest_password_sign_in.sql").read_text()
_CASCADE_TABLES = "('guest_sign_in_links', 'guest_sessions', 'guest_app_grants')"
_PREVIOUS_CASCADE_TABLES = "('guest_sign_in_links', 'guest_sessions')"

#: Each app a guest was sent a link for or signed in to, granted once, dated by first use.
BACKFILL = """
INSERT INTO guest_app_grants (id, tenant_id, guest_id, app_workspace_id,
                              created_at, updated_at)
SELECT gen_random_uuid(), used.tenant_id, used.guest_id, used.app_workspace_id,
       min(used.created_at), min(used.created_at)
FROM (
    SELECT tenant_id, guest_id, app_workspace_id, created_at FROM guest_sign_in_links
    UNION ALL
    SELECT tenant_id, guest_id, app_workspace_id, created_at FROM guest_sessions
) used
GROUP BY used.tenant_id, used.guest_id, used.app_workspace_id
    """


def upgrade() -> None:
    op.execute("""
        CREATE TABLE guest_app_grants (
            id uuid PRIMARY KEY,
            tenant_id uuid,
            guest_id uuid NOT NULL REFERENCES guests(id) ON DELETE CASCADE,
            app_workspace_id uuid NOT NULL REFERENCES app_workspaces(id) ON DELETE CASCADE,
            granted_by uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            CONSTRAINT uq_guest_app_grants_pair UNIQUE (guest_id, app_workspace_id)
        );
        CREATE INDEX ix_guest_app_grants_tenant_id ON guest_app_grants(tenant_id);
        CREATE INDEX ix_guest_app_grants_guest_id ON guest_app_grants(guest_id);
        CREATE INDEX ix_guest_app_grants_app_workspace_id ON guest_app_grants(app_workspace_id);
        CREATE INDEX ix_guest_app_grants_granted_by ON guest_app_grants(granted_by)
            WHERE granted_by IS NOT NULL;
    """)
    # Every app a guest was already sent a link for or signed in to stays theirs.
    op.execute(BACKFILL)
    table = next(
        table for table in tenant_tables(op.get_bind()) if table.name == "guest_app_grants"
    )
    for statement in install_statements(table):
        op.execute(statement)
    op.execute(
        "CREATE TRIGGER lodge_guest_state_write_guard "
        "BEFORE INSERT OR UPDATE OR DELETE ON public.guest_app_grants "
        "FOR EACH ROW EXECUTE FUNCTION lodge_private.guard_guest_state()"
    )
    op.execute(_GUARD)


def downgrade() -> None:
    op.execute(_PREVIOUS_AUTHORIZE)
    guard = _GUARD[_GUARD.index("CREATE OR REPLACE FUNCTION lodge_private.guard_guest_state()") :]
    op.execute(guard.replace(_CASCADE_TABLES, _PREVIOUS_CASCADE_TABLES))
    op.execute("DROP TABLE guest_app_grants")
