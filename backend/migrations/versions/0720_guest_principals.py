"""Guest principals, their credentials, consent and record links.

Revision ID: 0720
Revises: 0719
"""

from pathlib import Path

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0720"
down_revision = "0719"
branch_labels = None
depends_on = None

_TABLES = (
    "guests",
    "guest_identities",
    "guest_sign_in_links",
    "guest_sessions",
    "guest_guardianships",
    "guest_consents",
    "principal_record_links",
)


def upgrade() -> None:
    op.execute((Path(__file__).parents[1] / "sql" / "0720_guest_principals.sql").read_text())
    for table in tenant_tables(op.get_bind()):
        if table.name in _TABLES:
            for statement in install_statements(table):
                op.execute(statement)
    op.execute((Path(__file__).parents[1] / "sql" / "0720_guest_state_access.sql").read_text())


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP TRIGGER lodge_guest_state_write_guard ON {table}")
    op.execute("DROP FUNCTION lodge_private.guard_guest_state()")
    op.execute("DROP FUNCTION lodge_authorize_guest_state(text, text)")
    op.execute("DROP TABLE lodge_private.guest_state_receipts")
    op.execute("DROP TRIGGER lodge_guest_removed ON guests")
    op.execute("DROP FUNCTION lodge_private.remove_guest_access_facts()")
    op.execute("DROP TRIGGER lodge_guest_record_link_changed ON principal_record_links")
    op.execute("DROP FUNCTION lodge_private.sync_guest_record_link()")
    op.execute("DROP FUNCTION IF EXISTS lodge_public_app_binding_is_live(uuid, text)")
    op.execute("ALTER TABLE public_app_publications DROP COLUMN tiles")
    op.execute("DROP FUNCTION IF EXISTS lodge_project_has_access_tuples(uuid)")
    op.execute("DROP FUNCTION IF EXISTS lodge_viewer_access_keys(uuid)")
    op.execute("DROP FUNCTION IF EXISTS lodge_viewer_linked_records(uuid)")
    op.execute("UPDATE public_app_access_policies SET mode = 'link' WHERE mode = 'guest_link'")
    op.execute(
        "ALTER TABLE public_app_access_policies DROP CONSTRAINT ck_public_app_access_policies_mode"
    )
    op.execute(
        "ALTER TABLE public_app_access_policies ADD CONSTRAINT ck_public_app_access_policies_mode "
        "CHECK (mode IN ('link', 'signed_in'))"
    )
    constraint = "ck_public_app_access_policies_signed_in"
    op.execute(f"ALTER TABLE public_app_access_policies DROP CONSTRAINT {constraint}")
    op.execute(
        f"ALTER TABLE public_app_access_policies ADD CONSTRAINT {constraint} "
        "CHECK (mode = 'link' OR (issuer IS NOT NULL AND jsonb_array_length(audiences) > 0 "
        "AND jsonb_array_length(algorithms) > 0 AND "
        "((key_source = 'jwks_url' AND jwks_url IS NOT NULL) "
        "OR (key_source = 'jwks' AND jwks IS NOT NULL) "
        "OR (key_source = 'shared_secret' AND shared_secret_encrypted IS NOT NULL))))"
    )
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE {table}")
