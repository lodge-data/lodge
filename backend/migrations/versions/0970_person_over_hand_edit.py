"""A person's decision in an operation replaces an earlier hand edit it cannot read.

The current-profile patch receiver (0734, 0812) suppressed every operation
value that met a hand edit. The signed claim now names the properties a person
decided and when, and the receiver applies the rule of
``entity_profiles.hand_edits``: a hand edit made no later than the decision is
replaced, in the human layer and its ledger, which keeps the edit it replaced.
The receiver still answers with property names only.

Revision ID: 0970
Revises: 0969
"""

from __future__ import annotations

from alembic import op

revision = "0970_person_over_hand_edit"
down_revision = "0969_outbox_multi_sender"
branch_labels = None
depends_on = None

_PATCH_FUNCTION = "public.lodge_patch_current_profile(text,text,text)"

_DECLARE = "    ledger_entries jsonb:='{}'::jsonb;"
_DECLARE_REPLACED = _DECLARE + "\n    replaced jsonb:='{}'::jsonb;"

_LOOP = "        FOR field IN SELECT key,value FROM jsonb_each(patch->'properties') LOOP\n"
# A stored time with no offset is UTC, as in the Python rule. An edit with no
# recorded time is older than any decision.
_FIND_REPLACED = (
    r"""        SELECT coalesce(jsonb_object_agg(held.key,
                jsonb_build_object('value',held.value)||held.made),'{}') INTO replaced
        FROM (
            SELECT edit.key,edit.value,
                jsonb_build_object('actor_id',existing.user_overrides->'updated_by',
                                   'at',existing.user_overrides->'updated_at')
                || coalesce((SELECT jsonb_build_object('actor_id',ledger.payload->'actor_id',
                                                       'at',ledger.payload->'at')
                    FROM public.lodge_entity_ledger_rows(
                        target.id,target.project_branch_id,'human_edit','profile') ledger
                    WHERE ledger.key='property:'||edit.key),'{}') AS made
            FROM jsonb_each(coalesce(existing.user_overrides->'properties','{}')) edit
            WHERE patch->'properties' ? edit.key AND claim->'person_decisions' ? edit.key
        ) held
        WHERE coalesce(CASE WHEN held.made->>'at' ~ '(Z|[+-]\d\d:?\d\d)$'
                            THEN (held.made->>'at')::timestamptz
                            ELSE (held.made->>'at')::timestamp AT TIME ZONE 'UTC' END
                       <= (claim->'person_decisions'->held.key->>'at')::timestamptz,true);
        IF replaced<>'{}'::jsonb THEN
            existing.user_overrides:=jsonb_set(existing.user_overrides,'{properties}',
                (existing.user_overrides->'properties')
                    - ARRAY(SELECT jsonb_object_keys(replaced)));
        END IF;
"""
    + _LOOP
)

_ACTION_RETURN = (
    "        RETURN jsonb_build_object("
    "'changed',to_jsonb(changed),'suppressed',to_jsonb(suppressed));"
)
_STORE_REPLACED = """        IF replaced<>'{}'::jsonb THEN
            UPDATE public.entity_profiles SET
                user_overrides=existing.user_overrides||jsonb_build_object(
                    'properties',(existing.user_overrides->'properties')||(
                        SELECT jsonb_object_agg(edit.key,patch->'properties'->edit.key)
                        FROM jsonb_each(replaced) edit),
                    'updated_by',(SELECT decision.value->'person_id'
                        FROM jsonb_each(claim->'person_decisions') decision LIMIT 1),
                    'updated_at',patch->'updated_at'),
                last_user_edit_at=(patch->>'updated_at')::timestamp
                WHERE id=existing.id;
            PERFORM lodge_private.upsert_edit_ledger(target,'human_edit','profile','profile_edit',(
                SELECT jsonb_object_agg('property:'||edit.key,jsonb_build_object(
                    'value',patch->'properties'->edit.key,
                    'actor_id',claim->'person_decisions'->edit.key->'person_id',
                    'at',patch->'updated_at','operation_run_id',claim->'operation_run',
                    'replaced',edit.value))
                FROM jsonb_each(replaced) edit));
        END IF;
        RETURN jsonb_build_object('changed',to_jsonb(changed),'suppressed',to_jsonb(suppressed),
            'replaced',to_jsonb(ARRAY(SELECT jsonb_object_keys(replaced))));"""

_PAIRS = (
    (_DECLARE, _DECLARE_REPLACED),
    (_LOOP, _FIND_REPLACED),
    (_ACTION_RETURN, _STORE_REPLACED),
)


def _receiver(*, forward: bool) -> str:
    """The receiver's current definition with the rule added (or removed)."""

    definition = (
        op.get_bind()
        .exec_driver_sql(f"SELECT pg_get_functiondef('{_PATCH_FUNCTION}'::regprocedure)")
        .scalar()
    )
    for before, after in _PAIRS:
        old, new = (before, after) if forward else (after, before)
        if definition.count(old) != 1:
            raise RuntimeError(f"profile patch receiver changed: expected one {old[:60]!r}")
        definition = definition.replace(old, new)
    return definition


def upgrade() -> None:
    op.execute(_receiver(forward=True))


def downgrade() -> None:
    op.execute(_receiver(forward=False))
