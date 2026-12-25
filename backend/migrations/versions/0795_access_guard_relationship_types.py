"""The protected-input guard ignores relationships no rule path follows.

`guard_grant_input_statement` treated every changed relationship in a project
as an input of each rule that watches relationships. A grant rule that follows
only `manages` links therefore refused a scheduled import that deleted stale
`intake_submission_for` links, and the whole import failed. Removing or
retyping a relationship now needs authority only when its old or new type is on
one of the rule's entity paths, or when the rule classifies relationship
records themselves. That type test is now one function,
`rule_follows_relationship_type`, shared by the guard, the insert check
(`grant_insert_protected`) and grant withdrawal (`rule_reads_change`), so the
three can no longer disagree about which relationships are inputs. Entities,
property values on entities, and every other input kind are guarded as before.
"""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0795"
down_revision = "0794"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"
_GUARD = "lodge_private.guard_grant_input_statement()"
_EVERY_ROW = """        IF root_kind='asset_edge' THEN
            field_test := 'b IS DISTINCT FROM a';
        END IF;"""
# The rule's definition is a literal in the statement, so a bulk change reads
# no rule per row; kinds that are never narrowed skip the call entirely.
_TYPED_ROWS = """        IF root_kind='asset_edge' THEN
            field_test := 'b IS DISTINCT FROM a';
        ELSIF input_kind='relationship' OR root_kind='property_value' THEN
            field_test := format('(%s) AND lodge_private.rule_reads_input_type(%L::jsonb,$2,b,a)',
                field_test, rule.definition);
        END IF;"""


def _function(file: str, header: str) -> str:
    """The function a SQL file defines under `header`, as a replacement."""
    source = (_SQL / file).read_text()
    begin = source.index(header)
    end = source.index("$fn$;", begin) + len("$fn$;")
    return source[begin:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def _replace_guard_clause(old: str, new: str) -> None:
    definition = op.get_bind().scalar(text(f"SELECT pg_get_functiondef('{_GUARD}'::regprocedure)"))
    if definition.count(old) != 1:
        raise RuntimeError(f"{_GUARD} does not contain exactly one {old!r}")
    op.execute(definition.replace(old, new))


def upgrade() -> None:
    op.execute((_SQL / "0795_access_guard_relationship_types.sql").read_text())
    _replace_guard_clause(_EVERY_ROW, _TYPED_ROWS)


def downgrade() -> None:
    _replace_guard_clause(_TYPED_ROWS, _EVERY_ROW)
    for header in (
        "CREATE OR REPLACE FUNCTION lodge_private.rule_reads_change(",
        "CREATE OR REPLACE FUNCTION lodge_private.grant_insert_protected(",
    ):
        op.execute(_function("0790_access_record_holds_selected_types.sql", header))
    op.execute("DROP FUNCTION lodge_private.rule_reads_input_type(jsonb, text, jsonb, jsonb)")
    op.execute("DROP FUNCTION lodge_private.rule_follows_relationship_type(jsonb, text, text)")
