"""Enforce project read in Postgres.

Creates ``principal_readable_projects``, kept by triggers on the rows that
decide who reads a project, backfills it, and adds the ``lodge_project_read``
restrictive policy to every record table. Activation waits for the serving
runtime to converge: viewers and view-as sessions name their project in
``lodge.viewer_project_id``, which only the new runtime stamps. An embed token
records the project of its publication so its reader names that project too.

Revision ID: 0818
Revises: 0817
"""

from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

from backend.migrations import project_read_policy
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0818"
down_revision = "0817"
branch_labels = None
depends_on = None
requires_runtime_convergence = True

_TRIGGERS = (
    ("project_members", "lodge_readable_projects"),
    ("group_members", "lodge_readable_projects"),
    ("project_group_members", "lodge_readable_projects"),
    ("tenant_role_grants", "lodge_readable_projects"),
    ("role_definitions", "lodge_readable_projects"),
    ("users", "lodge_readable_projects_inserted"),
    ("users", "lodge_readable_projects_updated"),
    ("users", "lodge_readable_projects_deleted"),
    ("projects", "lodge_readable_projects_inserted"),
    ("projects", "lodge_readable_projects_updated"),
)
_FUNCTIONS = (
    "lodge_private.readable_projects_project_changed()",
    "lodge_private.readable_projects_user_changed()",
    "lodge_private.readable_projects_role_changed()",
    "lodge_private.readable_projects_tenant_grant_changed()",
    "lodge_private.readable_projects_project_group_changed()",
    "lodge_private.readable_projects_group_member_changed()",
    "lodge_private.readable_projects_member_changed()",
    "lodge_private.group_member_ids(uuid[])",
    "lodge_private.sync_readable_projects(uuid[], uuid[], boolean)",
)


_REPORT_FUNCTIONS = (
    "public.lodge_tenant_read_projects()",
    "public.lodge_authorize_tenant_capability_read(text, text)",
    "public.lodge_admin_project_asset_counts()",
    "public.lodge_admin_storage_footprint()",
    "public.lodge_admin_asset_health_exceptions(integer)",
    "public.lodge_admin_asset_health_summary()",
    "lodge_private.tenant_asset_statuses(boolean, uuid, uuid[])",
    "lodge_private.caller_visible_tuples()",
    "lodge_private.tenant_asset_inventory(boolean, uuid, uuid[])",
    "lodge_private.assert_tenant_capability(text)",
)
_GUARD = "lodge_private.indexed_timeseries_policy_valid()"
# The three indexed cohort probes share one body and one guard.
_PROBES = (
    "public.lodge_indexed_timeseries_candidates(uuid,uuid,text,text[],integer)",
    "public.lodge_indexed_timeseries_candidates_wide(uuid,uuid,text,text[],integer)",
    "public.lodge_filtered_timeseries_candidates(uuid,uuid,text,text[],integer,jsonb)",
)
_PINNED = "40165688944cae971b62a58ea167d9fa8ccc10e3c4951ca171a70516235eac17"
_POLICY_DIGEST = (
    "SELECT encode(public.digest(convert_to(string_agg(concat_ws('|',tablename,policyname,"
    "permissive,roles::text,cmd,coalesce(qual,''),coalesce(with_check,'')), E'\\n' "
    "ORDER BY tablename,policyname),'UTF8'),'sha256'),'hex') FROM pg_policies "
    "WHERE schemaname='public' AND tablename IN ('entity_timeseries_cache',"
    "'entity_timeseries_source_refs','principal_visible_tuples','projects') "
    "AND cmd IN ('SELECT','ALL')"
)
# Where each probe's source query filters on the caller's tenant, which the
# project-read condition follows. The leading newline keeps it from matching
# the deeper-indented copy in the filtered probe's batched step.
_ANCHOR = "\n        AND (tenant IS NULL OR cache.tenant_id = tenant)\n"
_PROJECT_READ = (
    "\n        AND p_project = ANY (ARRAY(SELECT readable.project_id\n"
    "                FROM public.principal_readable_projects readable\n"
    "                WHERE readable.principal_kind =\n"
    "                      current_setting('lodge.principal_kind', true)\n"
    "                  AND readable.principal_id = current_setting('lodge.principal_id', true)\n"
    "                UNION ALL SELECT receipt.project_id\n"
    "                FROM public.lodge_tenant_read_projects() AS receipt(project_id)\n"
    "                UNION ALL SELECT\n"
    "                NULLIF(current_setting('lodge.viewer_project_id', true), '')::uuid))"
)


def _live_definition(signature: str) -> str | None:
    return (
        op.get_bind()
        .execute(
            text("SELECT pg_get_functiondef(to_regprocedure(:signature))"),
            {"signature": signature},
        )
        .scalar()
    )


def _redefine(signature: str, old: str, new: str) -> None:
    """Replace ``old`` once in a live function; the grants it holds are kept."""
    definition = _live_definition(signature)
    if definition is None:
        return
    if definition.count(old) != 1:
        raise RuntimeError(f"{signature} no longer matches the reviewed definition")
    op.execute(text(definition.replace(old, new).replace(":", "\\:")))


def _pin_probes(fingerprint: str) -> None:
    """The probes run as their owner and repeat the policies by hand.

    They carry the project-read condition too, and the guard pins the digest
    of the policies it was reviewed against, which now include
    ``lodge_project_read``.
    """
    _redefine(_GUARD, f"'{_PINNED}'", f"'{fingerprint}'")
    for probe in _PROBES:
        _redefine(probe, _ANCHOR, _PROJECT_READ + _ANCHOR)


def _unpin_probes(fingerprint: str) -> None:
    _redefine(_GUARD, f"'{fingerprint}'", f"'{_PINNED}'")
    for probe in _PROBES:
        _redefine(probe, _PROJECT_READ + _ANCHOR, _ANCHOR)


def _add_embed_project() -> None:
    """An embed token's reader is confined to the project of the publication it embeds."""
    op.add_column(
        "asset_embed_tokens",
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE")),
    )
    op.create_index("ix_asset_embed_tokens_project_id", "asset_embed_tokens", ["project_id"])
    op.execute(
        "UPDATE asset_embed_tokens t SET project_id = d.project_id "
        "FROM published_datasets d WHERE t.asset_kind = 'published_dataset' AND t.asset_id = d.id"
    )


def upgrade() -> None:
    _add_embed_project()
    source = Path(__file__).parents[1] / "sql" / "0818_project_read_access.sql"
    op.execute(source.read_text())
    op.execute(
        text((Path(__file__).parents[1] / "sql" / "0818_tenant_capability_read.sql").read_text())
    )
    # Tenant reports that need every project's counts without reading its records.
    op.execute(
        text((Path(__file__).parents[1] / "sql" / "0818_tenant_admin_aggregates.sql").read_text())
    )
    # One set-based pass under the same advisory lock the triggers take.
    op.execute("SELECT lodge_private.sync_readable_projects(NULL, NULL)")
    # Each policy is its own short transaction: CREATE POLICY waits only for
    # other DDL and vacuum, never for readers or writers, and a busy table is
    # retried rather than queued behind.
    execute_with_lock_retries(
        op,
        [
            project_read_policy.create_statement(t, sources=False)
            for t in project_read_policy.RECORD_TABLES
        ],
    )
    fingerprint = op.get_bind().execute(text(_POLICY_DIGEST)).scalar_one()
    _pin_probes(fingerprint)


def downgrade() -> None:
    op.drop_index("ix_asset_embed_tokens_project_id", table_name="asset_embed_tokens")
    op.drop_column("asset_embed_tokens", "project_id")
    _unpin_probes(op.get_bind().execute(text(_POLICY_DIGEST)).scalar_one())
    execute_with_lock_retries(
        op, [project_read_policy.drop_statement(t) for t in project_read_policy.RECORD_TABLES]
    )
    for table, trigger in _TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
    for signature in _REPORT_FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    op.execute("DROP VIEW IF EXISTS lodge_private.readable_project_grants")
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    op.execute("DROP TABLE IF EXISTS lodge_private.tenant_read_receipts")
    op.execute("DROP FUNCTION IF EXISTS lodge_private.tenant_capability_held(text, uuid, uuid)")
    op.execute("DROP TABLE IF EXISTS principal_readable_projects")
