"""The protected-input refusal names the access rule that refused the write.

``guard_grant_input_statement`` refused a write that changes records an access
rule reads, without authority or an approved source, with one fixed message.
Nothing recorded which rule refused it, so an automatic materialization that
was refused left nothing for a person to confirm: the run wrote no records,
so none were held, and the project's list of sheets waiting for confirmation
stayed empty while every automatic refresh failed.

The refusal now carries the rule's id in its DETAIL. The message, the SQLSTATE
and what the guard refuses are unchanged. The worker records the rule on the
failed run, and the waiting list names the sheet and that rule.

Revision ID: 0946_access_refusal_names_rule
Revises: 0945_fresh_combined_access
"""

from alembic import op
from sqlalchemy import text

revision = "0946_access_refusal_names_rule"
down_revision = "0945_fresh_combined_access"
branch_labels = None
depends_on = None

_GUARD = "lodge_private.guard_grant_input_statement()"
_RAISE = (
    "            RAISE EXCEPTION 'Changing protected access inputs requires "
    "current authority or an approved source'\n"
    "                USING ERRCODE='42501'"
)
_UNNAMED = _RAISE + ";"
_NAMED = _RAISE + ", DETAIL=format('access rule %s', rule.id);"


def _replace_guard_clause(old: str, new: str) -> None:
    definition = op.get_bind().scalar(text(f"SELECT pg_get_functiondef('{_GUARD}'::regprocedure)"))
    if definition.count(old) != 1:
        raise RuntimeError(f"{_GUARD} does not contain exactly one {old!r}")
    op.execute(definition.replace(old, new))


def upgrade() -> None:
    _replace_guard_clause(_UNNAMED, _NAMED)


def downgrade() -> None:
    _replace_guard_clause(_NAMED, _UNNAMED)
