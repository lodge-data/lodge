"""Serve Lodge on verified tenant custom domains.

* ``tenant_custom_domains.use_for_links``: the one verified domain per tenant
  that emailed links (password setup, guest sign-in) point at.
* ``app_ide_sessions.parent_origin``: the verified custom domain allowed to
  frame one editor session, recorded by the API for the isolated gateway.

* ``public_app_viewer_sessions``: short-lived credentials that let a member of
  an app's tenant, signed in to Lodge, read a hosted app published with the
  new ``organization`` access mode as themselves.
* ``tenant_domain_landings``: which hosted app each path of a verified domain
  opens.

Both new tables are tenant-policed like every other tenant table.

Online-safe: new tables and their policies are created in the migration's own
transaction (nothing reads them yet, and a rerun skips what exists). Changes to
live tables run as short, separately retried steps under the migration lock
timeout; widened checks are added ``NOT VALID`` and validated without blocking
writes; the partial unique index is built concurrently.

The tenant export's frozen column allowlist (0738) gains ``use_for_links``:
the JSON it was installed from now lists it, and an already-installed
manifest row is brought in line here.
"""

import sqlalchemy as sa
from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables
from backend.migrations.concurrent_indexes import ensure_index_concurrently
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0750"
down_revision = "0749"
branch_labels = None
depends_on = None

_NEW_TABLES = ("public_app_viewer_sessions", "tenant_domain_landings")
_MODES_BEFORE = "'link', 'signed_in', 'guest_link'"
_MODES_AFTER = "'link', 'signed_in', 'guest_link', 'organization'"
_SIGNED_IN_CHECK = (
    "mode IN ({modes}) OR (issuer IS NOT NULL "
    "AND jsonb_array_length(audiences) > 0 "
    "AND jsonb_array_length(algorithms) > 0 AND ("
    "(key_source = 'jwks_url' AND jwks_url IS NOT NULL) "
    "OR (key_source = 'jwks' AND jwks IS NOT NULL) "
    "OR (key_source = 'shared_secret' AND shared_secret_encrypted IS NOT NULL)))"
)


def _access_mode_steps(modes: str, lodge_issued: str) -> list[str]:
    """Swap both checks atomically as NOT VALID, then validate without blocking writes."""
    return [
        "ALTER TABLE public_app_access_policies "
        "DROP CONSTRAINT IF EXISTS ck_public_app_access_policies_mode, "
        "ADD CONSTRAINT ck_public_app_access_policies_mode "
        f"CHECK (mode IN ({modes})) NOT VALID, "
        "DROP CONSTRAINT IF EXISTS ck_public_app_access_policies_signed_in, "
        "ADD CONSTRAINT ck_public_app_access_policies_signed_in "
        f"CHECK ({_SIGNED_IN_CHECK.format(modes=lodge_issued)}) NOT VALID",
        "ALTER TABLE public_app_access_policies "
        "VALIDATE CONSTRAINT ck_public_app_access_policies_mode",
        "ALTER TABLE public_app_access_policies "
        "VALIDATE CONSTRAINT ck_public_app_access_policies_signed_in",
    ]


def _create_new_tables() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "public_app_viewer_sessions" not in existing:
        op.create_table(
            "public_app_viewer_sessions",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Column(
                "tenant_id",
                sa.Uuid(),
                sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "app_workspace_id",
                sa.Uuid(),
                sa.ForeignKey("app_workspaces.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("token_hash", sa.Text(), nullable=False),
            sa.Column("host", sa.Text(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("token_hash", name="uq_public_app_viewer_sessions_token_hash"),
        )
        for column in ("tenant_id", "app_workspace_id", "user_id"):
            op.create_index(
                f"ix_public_app_viewer_sessions_{column}", "public_app_viewer_sessions", [column]
            )
    if "tenant_domain_landings" not in existing:
        op.create_table(
            "tenant_domain_landings",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Column(
                "tenant_id",
                sa.Uuid(),
                sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "domain_id",
                sa.Uuid(),
                sa.ForeignKey("tenant_custom_domains.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("path", sa.Text(), nullable=False),
            sa.Column(
                "app_workspace_id",
                sa.Uuid(),
                sa.ForeignKey("app_workspaces.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.UniqueConstraint("domain_id", "path", name="uq_tenant_domain_landings_path"),
        )
        for column in ("tenant_id", "domain_id", "app_workspace_id"):
            op.create_index(
                f"ix_tenant_domain_landings_{column}", "tenant_domain_landings", [column]
            )
    for table in tenant_tables(op.get_bind()):
        if table.name in _NEW_TABLES:
            for statement in install_statements(table):
                op.execute(statement)


def upgrade() -> None:
    _create_new_tables()
    # The export allowlist names the column before it exists; the export reads
    # columns only when it runs.
    op.execute(
        "UPDATE lodge_private.admin_export_manifest "
        "SET columns = array_append(columns, 'use_for_links') "
        "WHERE mode = 'tenant' AND table_name = 'tenant_custom_domains' "
        "AND NOT ('use_for_links' = ANY(columns))"
    )
    # Constant defaults and nullable columns are catalog-only changes.
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE tenant_custom_domains "
            "ADD COLUMN IF NOT EXISTS use_for_links boolean NOT NULL DEFAULT false",
            "ALTER TABLE app_ide_sessions ADD COLUMN IF NOT EXISTS parent_origin varchar(300)",
            *_access_mode_steps(_MODES_AFTER, "'link', 'guest_link', 'organization'"),
        ],
    )
    ensure_index_concurrently(
        op,
        index_name="uq_tenant_custom_domains_link_domain",
        table_name="tenant_custom_domains",
        columns=["tenant_id"],
        expected_fragments=("UNIQUE", "(tenant_id)", "use_for_links"),
        unique=True,
        where=sa.text("use_for_links"),
    )


def downgrade() -> None:
    # Without the organization mode these apps would fall back to link access,
    # which opens them to anyone holding the link: stop serving them first.
    op.execute(
        "UPDATE public_app_publications SET revoked_at = now() "
        "WHERE revoked_at IS NULL AND app_workspace_id IN ("
        "SELECT app_workspace_id FROM public_app_access_policies WHERE mode = 'organization')"
    )
    op.execute("UPDATE public_app_access_policies SET mode = 'link' WHERE mode = 'organization'")
    execute_with_lock_retries(op, _access_mode_steps(_MODES_BEFORE, "'link', 'guest_link'"))
    op.drop_table("tenant_domain_landings")
    op.drop_table("public_app_viewer_sessions")
    op.execute(
        "UPDATE lodge_private.admin_export_manifest "
        "SET columns = array_remove(columns, 'use_for_links') "
        "WHERE mode = 'tenant' AND table_name = 'tenant_custom_domains'"
    )
    op.execute("DROP INDEX IF EXISTS uq_tenant_custom_domains_link_domain")
    op.drop_column("app_ide_sessions", "parent_origin")
    op.drop_column("tenant_custom_domains", "use_for_links")
