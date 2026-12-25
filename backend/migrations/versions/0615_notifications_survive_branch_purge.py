"""Notifications survive the purge of the branch their event fired on.

A notification pointed at its ``domain_events`` row with ON DELETE CASCADE, and
the inbox rendered it by joining that event. Purging a branch deletes the
branch's events, so it deleted every notification they had produced, and
notifications written with the branch label were purged directly.

Notifications now copy what they render (``verb``, ``payload``, ``actor_id``)
from their event, ``event_id`` keeps no foreign key, and the table joins
``UNBRANCHED_PLANE_TABLES``. This revision:

1. adds the three columns and copies them from each row's event, in
   committed batches;
2. drops the foreign key to ``domain_events``;
3. returns branch-labelled rows to Main. Where the same event was delivered
   to the same person on the same channel more than once (once per label),
   one row is kept, the Main one first, since Main is where the unique key
   ``(event_id, user_id, delivery)`` now holds;
4. makes the branch foreign key ON DELETE SET NULL and adds
   ``ck_notifications_unbranched``, validated after step 3;
5. indexes ``actor_id`` (concurrently) for its ON DELETE SET NULL key.

Each step is its own short, idempotent transaction (``execute_with_lock_retries``).

Revision ID: 0615
Revises: 0614
"""

from __future__ import annotations

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0615"
down_revision = "0614"
branch_labels = None
depends_on = None


def _drop_fks_to(target: str) -> str:
    return f"""
DO $$
DECLARE name text;
BEGIN
    FOR name IN
        SELECT conname FROM pg_constraint
        WHERE contype = 'f' AND conrelid = 'notifications'::regclass
          AND confrelid = '{target}'::regclass
    LOOP
        EXECUTE format('ALTER TABLE notifications DROP CONSTRAINT %I', name);
    END LOOP;
END $$
"""


def _branch_fk(delete_rule: str) -> str:
    return (
        _drop_fks_to("project_branches")
        + ";\nALTER TABLE notifications ADD CONSTRAINT notifications_project_branch_id_fkey "
        "FOREIGN KEY (project_branch_id) REFERENCES project_branches(id) "
        f"ON DELETE {delete_rule} NOT VALID"
    )


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE notifications ADD COLUMN IF NOT EXISTS verb varchar(128), "
            "ADD COLUMN IF NOT EXISTS payload jsonb NOT NULL DEFAULT '{}'::jsonb, "
            "ADD COLUMN IF NOT EXISTS actor_id uuid",
            # Batches of 5,000, each committed, so no statement locks the
            # whole table. Every row still has its event here (the key is
            # dropped by the next step).
            "DO $$ DECLARE moved int; BEGIN LOOP "
            "UPDATE notifications n SET verb = e.verb, payload = e.payload, "
            "actor_id = e.actor_id FROM domain_events e WHERE e.id = n.event_id "
            "AND n.id IN (SELECT id FROM notifications WHERE verb IS NULL LIMIT 5000); "
            "GET DIAGNOSTICS moved = ROW_COUNT; COMMIT; EXIT WHEN moved = 0; "
            "END LOOP; END $$",
            _drop_fks_to("domain_events"),
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint "
            "WHERE conname = 'notifications_actor_id_fkey') THEN "
            "ALTER TABLE notifications ADD CONSTRAINT notifications_actor_id_fkey "
            "FOREIGN KEY (actor_id) REFERENCES users(id) ON DELETE SET NULL NOT VALID; "
            "END IF; END $$",
            "DELETE FROM notifications n USING ("
            "SELECT id, row_number() OVER (PARTITION BY event_id, user_id, delivery "
            "ORDER BY (project_branch_id IS NULL) DESC, delivered_at, id) AS rank "
            "FROM notifications WHERE (event_id, user_id, delivery) IN ("
            "SELECT event_id, user_id, delivery FROM notifications "
            "WHERE project_branch_id IS NOT NULL)) twin "
            "WHERE n.id = twin.id AND twin.rank > 1;\n"
            "UPDATE notifications SET project_branch_id = NULL "
            "WHERE project_branch_id IS NOT NULL",
            _branch_fk("SET NULL"),
            "ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notifications_unbranched;\n"
            "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_unbranched "
            "CHECK (project_branch_id IS NULL) NOT VALID",
            "ALTER TABLE notifications VALIDATE CONSTRAINT ck_notifications_unbranched",
            "ALTER TABLE notifications VALIDATE CONSTRAINT notifications_project_branch_id_fkey",
            "ALTER TABLE notifications VALIDATE CONSTRAINT notifications_actor_id_fkey",
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_notifications_actor_id "
            "ON notifications (actor_id)",
        ],
    )


def downgrade() -> None:
    # Notifications whose event is gone cannot point at it again.
    execute_with_lock_retries(
        op,
        [
            "DROP INDEX CONCURRENTLY IF EXISTS ix_notifications_actor_id",
            "ALTER TABLE notifications DROP CONSTRAINT IF EXISTS ck_notifications_unbranched",
            _branch_fk("CASCADE"),
            "DELETE FROM notifications n WHERE NOT EXISTS "
            "(SELECT 1 FROM domain_events e WHERE e.id = n.event_id)",
            "ALTER TABLE notifications ADD CONSTRAINT notifications_event_id_fkey "
            "FOREIGN KEY (event_id) REFERENCES domain_events(id) ON DELETE CASCADE",
            "ALTER TABLE notifications DROP CONSTRAINT IF EXISTS notifications_actor_id_fkey, "
            "DROP COLUMN IF EXISTS actor_id, DROP COLUMN IF EXISTS payload, "
            "DROP COLUMN IF EXISTS verb",
        ],
    )
