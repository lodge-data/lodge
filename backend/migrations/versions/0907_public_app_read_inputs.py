"""Journal every input of a hosted app's ontology reads, per project and input table.

The viewer-keyed hosted-app read cache (``modules/public_apps/read_cache``) serves
stored bytes only while each table its reads and their row-level security consult
is unchanged. The policy clock's trigger (0740, 0754) already observes most of
them and now also journals the input it saw; the tables it does not observe, or
observes only for project-owned rows, get their own statement triggers here.
"""

from pathlib import Path

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0907_public_app_read_inputs"
down_revision = "0906_membership_stats_freshness"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"

#: Inputs outside the policy clock, with how a changed row names its project.
JOURNALED_TABLES: dict[str, str] = {
    "public.entity_profiles": "project",
    "public.entity_search_terms": "project",
    "public.entity_tombstones": "project",
    "public.asset_avatars": "project_or_tenant",
    "public.entity_type_definitions": "project_or_tenant",
    "public.ontology_property_definitions": "project_or_tenant",
    "public.relationship_type_definitions": "project_or_tenant",
    "public.ontology_operation_type_definitions": "project_or_tenant",
    "public.ontology_object_states": "project",
    "public.ontology_operation_runs": "project",
    "public.app_workspaces": "project",
    "public.publication_source_projects": "publication",
}
_ACTIONS = ("insert", "update", "delete", "truncate")


def _trigger_steps() -> list[str]:
    steps = []
    for table, mode in JOURNALED_TABLES.items():
        for action in _ACTIONS:
            references = []
            if action in {"update", "delete"}:
                references.append("OLD TABLE AS read_input_old")
            if action in {"insert", "update"}:
                references.append("NEW TABLE AS read_input_new")
            transition = f"REFERENCING {' '.join(references)}" if references else ""
            steps.append(
                f"CREATE OR REPLACE TRIGGER lodge_read_input_{action} "
                f"AFTER {action.upper()} ON {table} {transition} FOR EACH STATEMENT "
                f"EXECUTE FUNCTION lodge_private.read_input_changed('{mode}')"
            )
    return steps


def upgrade() -> None:
    op.execute((_SQL / "0907_public_app_read_inputs.sql").read_text())
    # Each trigger takes its table's lock briefly and on its own, so a busy
    # writer delays one step instead of the whole migration.
    execute_with_lock_retries(op, _trigger_steps())


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            f"DROP TRIGGER IF EXISTS lodge_read_input_{action} ON {table}"
            for table in JOURNALED_TABLES
            for action in _ACTIONS
        ],
    )
    clock = (_SQL / "0754_network_admission_transaction_clock.sql").read_text()
    op.execute(clock.split("REVOKE ALL ON FUNCTION", 1)[0])
    op.execute("DROP FUNCTION IF EXISTS public.lodge_public_app_read_fence(uuid, text[])")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_public_app_read_inputs_journaled(text[])")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_compact_public_app_read_inputs(integer)")
    op.execute("DROP FUNCTION IF EXISTS lodge_private.read_input_changed()")
    op.execute("DROP TABLE IF EXISTS lodge_private.read_input_changes")
