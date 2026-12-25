"""Widening classification changes no longer hide the project while they apply.

Saving a new version of a read classification rule raised the refresh barrier:
every governed record in the project was hidden until the worker applied the
version, which takes minutes on a large project. When
the new version only adds options to alternative scopes matched on any key, every
record's current requirement is at least as strict as the new one, so it can
stay in force. `access_rules.pending_widens`, kept only by a trigger, marks
that case, and the four checks that treat an unapplied rule as a denial skip
it: the refresh barrier (`lodge_pending_access_projects`), the per-record
denial receiver, the operation completeness assertion and the network binary
check. Aggregate certification and table-row review still wait for the apply.
"""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0801"
down_revision = "0800"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"
_BARRIERS = (
    ("public.lodge_pending_access_projects()", "r"),
    ("public.lodge_denied_access_operations(uuid,text,uuid[],text)", "r"),
    ("lodge_private.assert_complete_access_operations(uuid,text,uuid,text[])", "r"),
    ("lodge_private.network_binary_pending(uuid,text)", "rule"),
)


def _unapplied(alias: str) -> str:
    return f"{alias}.applied_version<>{alias}.version"


def _blocking(alias: str) -> str:
    return f"({_unapplied(alias)} AND NOT {alias}.pending_widens)"


def _replace(signature: str, old: str, new: str) -> None:
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": signature},
    )
    if definition.count(old) != 1:
        raise RuntimeError(f"{signature} does not contain exactly one {old!r}")
    op.execute(definition.replace(old, new))


def _bound_locks() -> None:
    # The refresh barrier reads access_rules in every governed table's policy;
    # a queued exclusive lock here would stall all of those reads.
    op.execute("SET LOCAL lock_timeout='5s'")


def upgrade() -> None:
    _bound_locks()
    op.execute((_SQL / "0801_access_widening_changes.sql").read_text())
    for signature, alias in _BARRIERS:
        _replace(signature, _unapplied(alias), _blocking(alias))


def downgrade() -> None:
    _bound_locks()
    for signature, alias in _BARRIERS:
        _replace(signature, _blocking(alias), _unapplied(alias))
    op.execute("DROP TRIGGER lodge_access_rule_pending_widens ON public.access_rules")
    op.execute("DROP FUNCTION lodge_private.access_rule_pending_widens()")
    op.execute("ALTER TABLE public.access_rules DROP COLUMN pending_widens")
    op.execute("DROP FUNCTION lodge_private.classification_widens(jsonb, jsonb)")
