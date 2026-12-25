"""Record every change of a record's access requirement, not only those set directly.

The evidence triggers of 0961 fire on ``UPDATE OF access_tuple_id``: only when
the statement itself sets that column. An access pass sets a record's own
requirement (``own_access_tuple_id``), and a trigger before the write derives
``access_tuple_id`` from it, so a record's requirement changed with nothing
recorded and persona checks could not say what moved it. The triggers now fire
on any update that changes the value, whoever set it.

What changed before this ran stays unrecorded.

Revision ID: 0974_record_requirement_evidence
Revises: 0973_durable_input_trust
"""

from __future__ import annotations

from alembic import op

revision = "0974_record_requirement_evidence"
down_revision = "0973_durable_input_trust"
branch_labels = None
depends_on = None


def _fire_on(before: str, after: str) -> None:
    """Rewrite each table's own trigger, which names its record kind and branch column."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        f"""
        DO $patch$
        DECLARE item record; definition text;
        BEGIN
            FOR item IN
                SELECT t.oid FROM pg_trigger t
                WHERE t.tgname = 'lodge_access_evidence_requirement' AND NOT t.tgisinternal
                ORDER BY t.tgrelid::regclass::text
            LOOP
                definition := pg_get_triggerdef(item.oid);
                IF strpos(definition, '{before}') = 0 THEN
                    RAISE EXCEPTION 'Unexpected evidence trigger: %', definition;
                END IF;
                definition := replace(definition, '{before}', '{after}');
                EXECUTE regexp_replace(
                    definition, '^CREATE TRIGGER', 'CREATE OR REPLACE TRIGGER');
            END LOOP;
        END
        $patch$;
        """
    )


_NAMED = " AFTER UPDATE OF access_tuple_id ON "
_ANY = " AFTER UPDATE ON "


def upgrade() -> None:
    _fire_on(_NAMED, _ANY)


def downgrade() -> None:
    _fire_on(_ANY, _NAMED)
