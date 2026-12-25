"""Keep mapping input approvals valid across output-only write-back settings."""

from pathlib import Path

from alembic import op

revision = "0960_mapping_input_identity"
down_revision = "0959_field_scoped_mirror_reads"
branch_labels = None
depends_on = None


def _leased_run_guard() -> str:
    """Reuse only the leased-run guard, without reinstalling the old approval writer."""
    sql = (Path(__file__).parents[1] / "sql" / "0845_branch_mapping_approvals.sql").read_text()
    start = sql.index("CREATE OR REPLACE FUNCTION lodge_private.grant_input_source_approval(")
    return sql[start : sql.index("$fn$;", start) + len("$fn$;")]


def upgrade() -> None:
    # Preserve original evidence. Unknown columns and nested config keys stay pinned.
    op.execute("""
        CREATE FUNCTION public.lodge_mapping_input(snapshot jsonb) RETURNS jsonb
        LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SECURITY INVOKER
        SET search_path=pg_catalog AS $fn$
            SELECT snapshot - ARRAY['source_writeback','updated_at']::text[]
        $fn$;
    """)
    guard = _leased_run_guard()
    original = "approval.source_snapshot->'mapping'=to_jsonb(mapping)"
    if guard.count(original) != 1:
        raise RuntimeError("Expected exactly one mapping comparison in the leased-run guard")
    op.execute(
        guard.replace(
            original,
            "public.lodge_mapping_input(approval.source_snapshot->'mapping')="
            "public.lodge_mapping_input(to_jsonb(mapping))",
        )
    )


def downgrade() -> None:
    op.execute(_leased_run_guard())
    op.execute("DROP FUNCTION public.lodge_mapping_input(jsonb)")
