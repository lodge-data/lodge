"""Restore independent field requirements in the survivor projection."""

from pathlib import Path

from alembic import op

revision = "0839_field_source_projection"
down_revision = "0838_branch_property_main"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql" / "0799_fold_released_member_values.sql"
_SIGNATURE = "CREATE OR REPLACE FUNCTION lodge_private.project_property_values("
_RULES = "lodge_private.property_rule_contributions"
_ALL_SOURCES = "lodge_private.access_field_sources"


def _function(*, all_sources: bool) -> str:
    source = _SQL.read_text()
    start = source.index(_SIGNATURE)
    end = source.index("$fn$;", start) + len("$fn$;")
    function = source[start:end]
    if function.count(_RULES) != 3:
        raise RuntimeError("Unexpected property projection function")
    return function.replace(_RULES, _ALL_SOURCES) if all_sources else function


def upgrade() -> None:
    # Block field-source writes until both the function and its repair commit.
    # The bounded lock/statement timeouts leave a busy deployment unchanged.
    op.execute("SET LOCAL lock_timeout = '250ms'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.execute("LOCK TABLE public.access_requirement_contributions IN SHARE MODE")
    op.execute(_function(all_sources=True))
    op.execute("""
        DO $repair$
        DECLARE target record;
        BEGIN
            FOR target IN
                SELECT DISTINCT project_id, target_kind, target_id
                FROM public.access_requirement_contributions
                WHERE property_name IS NOT NULL
                ORDER BY project_id, target_kind, target_id
            LOOP
                PERFORM lodge_private.refresh_property_projection(
                    target.project_id, target.target_kind, target.target_id
                );
            END LOOP;
        END
        $repair$
    """)


def downgrade() -> None:
    # The older schema already has access_field_sources. Keep the security fix
    # during rollback rather than restoring a function that can expose fields.
    op.execute(_function(all_sources=True))
