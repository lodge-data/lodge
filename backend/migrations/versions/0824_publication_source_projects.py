"""Let a published app read other projects their owners approve.

Creates ``publication_source_projects`` (what a hosted publication or an external
app asked to read and what each source project decided) and ``lodge_viewer_source_projects()``, the
function the project-read policy adds to its single array. The policy of every
record table, and the four indexed timeseries probes that repeat it by hand,
are replaced to read it. The function returns nothing unless the transaction
names a publication in ``lodge.viewer_publication_id``, so no other caller's
reads change.

Revision ID: 0824
Revises: 0823a
"""

from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables
from backend.migrations import project_read_policy
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0824"
down_revision = "0823a"
branch_labels = None
depends_on = None

_TABLE = "publication_source_projects"
_FUNCTION = "public.lodge_viewer_source_projects()"
_GUARD = "lodge_private.indexed_timeseries_policy_valid()"
_PROBES = (
    "public.lodge_indexed_timeseries_candidates(uuid,uuid,text,text[],integer)",
    "public.lodge_indexed_timeseries_candidates_wide(uuid,uuid,text,text[],integer)",
    "public.lodge_filtered_timeseries_candidates(uuid,uuid,text,text[],integer,jsonb)",
    # Revision 0821 built this one from 0818's project-read condition.
    "public.lodge_window_timeseries_candidates(uuid,uuid,text,text[],integer,jsonb,"
    "timestamp without time zone,timestamp without time zone)",
)
_POLICY_DIGEST = (
    "SELECT encode(public.digest(convert_to(string_agg(concat_ws('|',tablename,policyname,"
    "permissive,roles::text,cmd,coalesce(qual,''),coalesce(with_check,'')), E'\\n' "
    "ORDER BY tablename,policyname),'UTF8'),'sha256'),'hex') FROM pg_policies "
    "WHERE schemaname='public' AND tablename IN ('entity_timeseries_cache',"
    "'entity_timeseries_source_refs','principal_visible_tuples','projects') "
    "AND cmd IN ('SELECT','ALL')"
)
_ANCHOR = "\n        AND (tenant IS NULL OR cache.tenant_id = tenant)\n"
# The probes' project-read condition as revision 0818 wrote it, and as 0824 does.
_RECEIPTS = (
    "                UNION ALL SELECT receipt.project_id\n"
    "                FROM public.lodge_tenant_read_projects() AS receipt(project_id)\n"
)
_SOURCES = (
    "                UNION ALL SELECT source.project_id\n"
    "                FROM public.lodge_viewer_source_projects() AS source(project_id)\n"
)
_PROJECT_READ_BEFORE = (
    "\n        AND p_project = ANY (ARRAY(SELECT readable.project_id\n"
    "                FROM public.principal_readable_projects readable\n"
    "                WHERE readable.principal_kind =\n"
    "                      current_setting('lodge.principal_kind', true)\n"
    "                  AND readable.principal_id = current_setting('lodge.principal_id', true)\n"
    f"{_RECEIPTS}"
    "                UNION ALL SELECT\n"
    "                NULLIF(current_setting('lodge.viewer_project_id', true), '')::uuid))"
)
_PROJECT_READ_AFTER = _PROJECT_READ_BEFORE.replace(_RECEIPTS, _RECEIPTS + _SOURCES)
_POLICY_TABLES = tuple(
    table
    for table in project_read_policy.RECORD_TABLES
    if table not in project_read_policy.CHILD_TABLES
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


def _digest() -> str:
    return op.get_bind().execute(text(_POLICY_DIGEST)).scalar_one()


def _switch(*, sources: bool) -> None:
    """Move every policy and probe to the form with (or without) the source projects."""
    before = _digest()
    execute_with_lock_retries(
        op, [project_read_policy.alter_statement(t, sources=sources) for t in _POLICY_TABLES]
    )
    old, new = (
        (_PROJECT_READ_BEFORE, _PROJECT_READ_AFTER)
        if sources
        else (_PROJECT_READ_AFTER, _PROJECT_READ_BEFORE)
    )
    for probe in _PROBES:
        _redefine(probe, old + _ANCHOR, new + _ANCHOR)
    after = _digest()
    if after != before:
        # The guard pins the digest of the policies it was reviewed against.
        _redefine(_GUARD, f"'{before}'", f"'{after}'")


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("publication_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("external_app_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("added_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["publication_id"], ["public_app_publications.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["external_app_id"], ["external_apps.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["added_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["approved_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "num_nonnulls(publication_id, external_app_id) = 1",
            name="ck_publication_source_projects_one_app",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'revoked')",
            name="ck_publication_source_projects_status",
        ),
        sa.CheckConstraint(
            "(status = 'approved') = (approved_at IS NOT NULL)",
            name="ck_publication_source_projects_approved_at",
        ),
        sa.CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)",
            name="ck_publication_source_projects_revoked_at",
        ),
    )
    op.create_index(f"ix_{_TABLE}_tenant_id", _TABLE, ["tenant_id"])
    op.create_index(f"ix_{_TABLE}_publication_id", _TABLE, ["publication_id"])
    op.create_index(f"ix_{_TABLE}_external_app_id", _TABLE, ["external_app_id"])
    for column in ("publication_id", "external_app_id"):
        op.create_index(
            f"uq_{_TABLE}_{'publication' if column == 'publication_id' else 'external_app'}",
            _TABLE,
            [column, "source_project_id"],
            unique=True,
            postgresql_where=sa.text(f"{column} IS NOT NULL"),
        )
    op.create_index(f"ix_{_TABLE}_source", _TABLE, ["source_project_id", "status"])
    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)
    op.execute(
        (Path(__file__).parents[1] / "sql" / "0824_publication_source_projects.sql").read_text()
    )
    _switch(sources=True)


def downgrade() -> None:
    _switch(sources=False)
    op.execute(f"DROP FUNCTION IF EXISTS {_FUNCTION}")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_publication_is_live(uuid)")
    op.drop_table(_TABLE)
