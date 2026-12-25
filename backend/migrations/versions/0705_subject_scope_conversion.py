"""Retire legacy subject-scope policies.

Installs the actorless conversion-evidence kernel, refuses a database that
still uses the policies, and retains every other legacy subject row privately
(see ``backend/migrations/subject_scope_conversion.py``).
"""

from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.migrations.lock_retry import execute_with_lock_retries
from backend.migrations.policy_conversion import (
    input_evidence_installed,
    input_evidence_trigger_steps,
    install_input_evidence_functions,
)

revision = "0705"
down_revision = "0704b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if not input_evidence_installed(bind):
        install_input_evidence_functions(bind)
    if not bind.scalar(text("SELECT to_regclass('lodge_private.legacy_access_sources')")):
        op.execute(
            (Path(__file__).parents[1] / "sql" / "0705_legacy_access_sources.sql").read_text()
        )
    op.execute((Path(__file__).parents[1] / "sql" / "0705_entity_lineage_scope.sql").read_text())
    execute_with_lock_retries(op, lineage_scope_trigger_steps())
    # Content-table triggers take a short table lock each; retry them alone.
    execute_with_lock_retries(op, input_evidence_trigger_steps())
    from backend.migrations.subject_scope_conversion import (
        legacy_tables_present,
        retire_legacy_tables,
    )

    with op.get_context().autocommit_block():
        if legacy_tables_present(bind):
            retire_legacy_tables(bind.engine)


def lineage_scope_trigger_steps() -> list[str]:
    steps = []
    for table, suffix, function in (
        ("asset_edges", "edges", "entity_lineage_scope_edges_changed"),
        ("access_requirement_contributions", "sources", "entity_lineage_scope_sources_changed"),
    ):
        for operation in ("INSERT", "UPDATE", "DELETE"):
            refs = []
            if operation != "INSERT":
                refs.append(f"OLD TABLE AS lodge_old_scope_{suffix}")
            if operation != "DELETE":
                refs.append(f"NEW TABLE AS lodge_new_scope_{suffix}")
            steps.append(
                f"DROP TRIGGER IF EXISTS lodge_entity_scope_{suffix}_{operation.lower()} "
                f"ON public.{table}; "
                f"CREATE TRIGGER lodge_entity_scope_{suffix}_{operation.lower()} "
                f"AFTER {operation} ON public.{table} REFERENCING {' '.join(refs)} "
                f"FOR EACH STATEMENT EXECUTE FUNCTION lodge_private.{function}()"
            )
    return steps


def downgrade() -> None:
    raise RuntimeError(
        "Converted subject-scope decisions and their audit evidence must be retained"
    )
