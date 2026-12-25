"""Ledgered human edits and operation writes.

Profile edits, action writes and record creations become rows of
``ontology_entity_contributions`` with source kind ``human_edit`` or
``operation`` (guarantee G3). Existing overrides and action writes are
backfilled into the ledger, so nothing is lost and a rebuild can start from it.

Revision ID: 0812
Revises: 0811
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

from backend.core.ontology.branch_visibility import main_owned_sql

revision = "0812"
down_revision = "0811"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql" / "0812_edit_ledger.sql"
_PATCH_FUNCTION = "public.lodge_patch_current_profile(text,text,text)"

# The current-profile patch receiver (0734) writes the profile layers with the
# caller's authority. Each edit it makes is ledgered in the same statement, so
# a value withheld from the caller reaches the ledger without being read back.
_DECLARE = "field record; prior jsonb; run public.ontology_operation_runs;"
_DECLARE_LEDGER = _DECLARE + "\n    ledger_entries jsonb:='{}'::jsonb;"
_PROVENANCE = """                coalesce(existing.user_overrides->'properties','{}') ? field.key));
"""
_PROVENANCE_LEDGER = (
    _PROVENANCE
    + """            ledger_entries:=ledger_entries||jsonb_build_object(field.key,
                jsonb_build_object('value',field.value)||(provenance->field.key));
"""
)
_ACTION_RETURN = (
    "        RETURN jsonb_build_object("
    "'changed',to_jsonb(changed),'suppressed',to_jsonb(suppressed));"
)
_ACTION_RETURN_LEDGER = (
    "        PERFORM lodge_private.upsert_edit_ledger(\n"
    "            target,'operation','action','operation_writeback',ledger_entries);\n"
    + _ACTION_RETURN
)
_HUMAN_RETURN = "    RETURN '{}'::jsonb;\nEND"
_HUMAN_RETURN_LEDGER = (
    "    PERFORM lodge_private.upsert_edit_ledger(target,'human_edit','profile','profile_edit',\n"
    "        lodge_private.profile_patch_entries(patch));\n" + _HUMAN_RETURN
)


_MERGE_FUNCTION = "public.lodge_merge_entity_protected_values(uuid,uuid,uuid[])"
_PROFILE_MERGE = """    IF cardinality(fields)>0 THEN
        PERFORM lodge_private.merge_protected_profile_state(p_project,p_keeper,p_victims);
    END IF;
"""
_PROFILE_FUNCTION = "lodge_private.merge_protected_profile_state"


def _merge_function(*, with_profile_merge: bool) -> str:
    """The protected-value merge with or without its call to the profile-state helper.

    The helper had no caller outside this function, and this function has none
    in runtime code. Its profile-layer merge is the one step that wrote
    ``user_overrides`` and ``action_writeback`` outside the ledger, so it goes.
    """

    definition = (
        op.get_bind()
        .exec_driver_sql(f"SELECT pg_get_functiondef('{_MERGE_FUNCTION}'::regprocedure)")
        .scalar()
    )
    return (
        _replace_once(definition, "    RETURN fields;", _PROFILE_MERGE + "    RETURN fields;")
        if with_profile_merge
        else _replace_once(definition, _PROFILE_MERGE, "")
    )


def _profile_function_sql() -> str:
    text = (Path(__file__).parents[1] / "sql" / "0736_merge_protected_values.sql").read_text()
    start = text.index(f"CREATE FUNCTION {_PROFILE_FUNCTION}(")
    end = text.index("$fn$;\n", start) + len("$fn$;\n")
    return text[start:end]


def _replace_once(definition: str, old: str, new: str) -> str:
    if definition.count(old) != 1:
        raise RuntimeError(f"profile patch receiver changed: expected one {old[:60]!r}")
    return definition.replace(old, new)


def _patch_receiver(forward: bool) -> str:
    """The receiver's current definition with the ledger writes added (or removed)."""

    definition = (
        op.get_bind()
        .exec_driver_sql(f"SELECT pg_get_functiondef('{_PATCH_FUNCTION}'::regprocedure)")
        .scalar()
    )
    pairs = (
        (_DECLARE, _DECLARE_LEDGER),
        (_PROVENANCE, _PROVENANCE_LEDGER),
        (_ACTION_RETURN, _ACTION_RETURN_LEDGER),
        (_HUMAN_RETURN, _HUMAN_RETURN_LEDGER),
    )
    for plain, ledgered in pairs:
        definition = (
            _replace_once(definition, plain, ledgered)
            if forward
            else _replace_once(definition, ledgered, plain)
        )
    return definition


def upgrade() -> None:
    # The table is small where this runs first, so a plain CREATE INDEX is
    # enough. It answers the newest mention of an entity for the in-order path.
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_oec_canonical_created "
        "ON ontology_entity_contributions (canonical_entity_id, created_at, id)"
    )
    op.execute(
        _SQL.read_text().replace(
            "%MAIN_C%", main_owned_sql("c", table="ontology_entity_contributions")
        )
    )
    op.execute(_patch_receiver(forward=True))
    op.execute(_merge_function(with_profile_merge=False))
    op.execute(f"DROP FUNCTION {_PROFILE_FUNCTION}(uuid,uuid,uuid[])")
    op.execute("SELECT lodge_private.backfill_edit_ledger()")


def downgrade() -> None:
    """Remove the machinery; the ledger rows stay, as they hold edits."""

    op.execute("DROP INDEX IF EXISTS ix_oec_canonical_created")
    op.execute(_profile_function_sql())
    op.execute(f"REVOKE ALL ON FUNCTION {_PROFILE_FUNCTION}(uuid,uuid,uuid[]) FROM PUBLIC")
    op.execute(_merge_function(with_profile_merge=True))
    op.execute(_patch_receiver(forward=False))
    op.execute(
        "DROP POLICY IF EXISTS lodge_edit_ledger_read ON public.ontology_entity_contributions"
    )
    op.execute("DROP FUNCTION IF EXISTS lodge_private.backfill_edit_ledger(uuid)")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_ledger_action_writeback(uuid,uuid)")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_ledger_user_overrides(uuid,uuid)")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_entity_ledger_rows(uuid,uuid,text,text)")
    op.execute("DROP FUNCTION IF EXISTS lodge_private.profile_patch_entries(jsonb)")
    op.execute(
        "DROP FUNCTION IF EXISTS "
        "lodge_private.upsert_edit_ledger(public.entities,text,text,text,jsonb)"
    )
