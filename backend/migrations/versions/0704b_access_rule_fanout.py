"""Keep rule fan-out proportional to the rules that can concern a record.

Record holds and the protected-input guard ran every enabled classification
rule for every changed record. 0705 converts each record carrying stored
subject evidence into its own exact-ID rule, so a project of N such records
paid N rules on each of N record writes. A rule that selects records by id now
holds and guards only those records, and an update that leaves every row's
semantic projection unchanged skips the guard outright.
"""

from pathlib import Path

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0704b"
down_revision = "0704a"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def _function(file: str, header: str) -> str:
    """The function a SQL file defines under `header`, as a replacement."""
    source = (_SQL / file).read_text()
    begin = source.index(header)
    end = source.index("$fn$;", begin) + len("$fn$;")
    return source[begin:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def rule_scope_steps() -> list[str]:
    """Keep each rule's id scope current, then backfill every existing rule."""
    return [
        "DROP TRIGGER IF EXISTS lodge_access_rule_scope ON public.access_rules; "
        "CREATE TRIGGER lodge_access_rule_scope AFTER INSERT OR UPDATE OF definition,project_id "
        "ON public.access_rules FOR EACH ROW "
        "EXECUTE FUNCTION lodge_private.sync_access_rule_scope()",
        "INSERT INTO lodge_private.access_rule_scopes(rule_id,project_id,selector_ids,"
        "reads_related) SELECT r.id,r.project_id,lodge_private.rule_selector_ids(r.definition),"
        "jsonb_path_exists(r.definition,'$.** ? (@.source == \"related\")') "
        "FROM public.access_rules r ON CONFLICT (rule_id) DO UPDATE SET "
        "project_id=EXCLUDED.project_id,selector_ids=EXCLUDED.selector_ids,"
        "reads_related=EXCLUDED.reads_related",
    ]


def upgrade() -> None:
    op.execute((_SQL / "0704b_access_rule_fanout.sql").read_text())
    execute_with_lock_retries(op, rule_scope_steps())


def downgrade() -> None:
    op.execute(
        _function(
            "0699_access_operations.sql",
            "CREATE OR REPLACE FUNCTION lodge_private.hold_access_record(",
        )
    )
    op.execute(
        _function(
            "0698_access_grant_inputs.sql",
            "CREATE FUNCTION lodge_private.guard_grant_input_statement(",
        )
    )
    op.execute("DROP FUNCTION lodge_private.rules_concerning(uuid[],text[],boolean)")
    op.execute("DROP TRIGGER lodge_access_rule_scope ON public.access_rules")
    op.execute("DROP FUNCTION lodge_private.sync_access_rule_scope()")
    op.execute("DROP TABLE lodge_private.access_rule_scopes")
    op.execute("DROP FUNCTION lodge_private.rule_selector_ids(jsonb)")
    op.execute("DROP FUNCTION lodge_private.rule_may_select_ids(jsonb,text[])")
    op.execute("DROP FUNCTION lodge_private.access_family_ids(uuid[],text,uuid[])")
