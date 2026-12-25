"""Connections no longer hold a schedule: finish moving it to pipelines, then drop it.

Contract step, run only after every runtime is on the release that reads
schedules from pipeline triggers (``requires_runtime_convergence``):

1. Any connection still marked to sync on a schedule whose schedule never moved
   onto a pipeline gets an interval trigger on the oldest pipeline that syncs
   it, starting at that pipeline's sync steps for it. When no pipeline syncs
   such a connection the migration stops and names every one: a schedule is
   never dropped silently.
2. Interval and cron triggers lose the legacy ``config.connector_id`` label.
   0783 already wrote their scope as ``start_node_keys``; one the previous
   release wrote during the deploy window gets its scope here before the label
   goes, so no schedule ever widens to the whole pipeline. One naming a
   connection no step of its pipeline syncs is turned off first, as 0783 does.
3. The three schedule columns and their partial index are dropped.
"""

from alembic import op

from backend.migrations.concurrent_indexes import drop_index_concurrently
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0784"
down_revision = "0783"
branch_labels = None
depends_on = None
requires_runtime_convergence = True

_BOUNDED = "SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='60s'; "

_UNMOVED = """
    SELECT c.id
    FROM connector_configs AS c
    WHERE c.auto_sync_enabled
      AND NOT EXISTS (
          SELECT 1
          FROM managed_pipeline_triggers AS t
          JOIN managed_pipeline_definitions AS d ON d.id = t.definition_id
          WHERE t.trigger_type = 'interval'
            AND t.config ->> 'connector_id' = c.id::text
            AND d.archived_at IS NULL
      )
      AND NOT EXISTS (
          SELECT 1 FROM managed_pipeline_triggers AS moved
          WHERE moved.trigger_key = 'connector_schedule_' || replace(c.id::text, '-', '')
      )
"""

MOVE_UNMOVED_SCHEDULES = f"""
DO $move$
DECLARE
    orphaned uuid[];
BEGIN
    SELECT array_agg(u.id ORDER BY u.id) INTO orphaned
    FROM ({_UNMOVED}) AS u
    WHERE NOT EXISTS (
        SELECT 1
        FROM managed_pipeline_definitions AS d
        JOIN managed_pipeline_nodes AS n
          ON n.definition_id = d.id AND n.node_type = 'connector_sync' AND n.enabled
        JOIN connector_configs AS c ON c.id = u.id
        WHERE d.archived_at IS NULL
          AND d.project_id = c.project_id
          AND d.tenant_id IS NOT DISTINCT FROM c.tenant_id
          AND n.config ->> 'connector_id' = c.id::text
    );
    IF orphaned IS NOT NULL THEN
        RAISE EXCEPTION
            '% connection(s) still sync on a schedule but no pipeline syncs them: %. '
            'Add a pipeline with a sync step for each, then rerun the migration.',
            cardinality(orphaned), orphaned;
    END IF;

    INSERT INTO managed_pipeline_triggers (
        id, tenant_id, project_id, project_branch_id, definition_id,
        trigger_key, trigger_type, display_name, config, enabled, next_fire_at
    )
    SELECT DISTINCT ON (c.id)
        gen_random_uuid(), d.tenant_id, d.project_id, d.project_branch_id, d.id,
        'connector_schedule_' || replace(c.id::text, '-', ''),
        'interval',
        'Sync schedule',
        jsonb_build_object(
            'interval_minutes', coalesce(c.sync_interval_minutes, 60),
            'start_node_keys', (
                SELECT jsonb_agg(sn.node_key ORDER BY sn.node_key)
                FROM managed_pipeline_nodes AS sn
                WHERE sn.definition_id = d.id
                  AND sn.node_type = 'connector_sync'
                  AND sn.enabled
                  AND sn.config ->> 'connector_id' = c.id::text
            ),
            'system_default', true
        ),
        true,
        coalesce(c.next_sync_at, now())
    FROM ({_UNMOVED}) AS u
    JOIN connector_configs AS c ON c.id = u.id
    JOIN managed_pipeline_definitions AS d
      ON d.archived_at IS NULL
     AND d.project_id = c.project_id
     AND d.tenant_id IS NOT DISTINCT FROM c.tenant_id
    JOIN managed_pipeline_nodes AS n
      ON n.definition_id = d.id AND n.node_type = 'connector_sync' AND n.enabled
     AND n.config ->> 'connector_id' = c.id::text
    ORDER BY c.id, d.project_branch_id NULLS FIRST, d.created_at, d.id;
END
$move$
"""

HOLD_UNMATCHED_SCHEDULES = """
UPDATE managed_pipeline_triggers AS t
SET enabled = false
WHERE t.trigger_type IN ('interval', 'cron')
  AND t.enabled
  AND t.config ? 'connector_id'
  AND NOT (t.config ? 'start_node_keys' OR t.config ? 'target_node_keys')
  AND NOT EXISTS (
      SELECT 1 FROM managed_pipeline_nodes AS n
      WHERE n.definition_id = t.definition_id
        AND n.node_type = 'connector_sync'
        AND n.config ->> 'connector_id' = t.config ->> 'connector_id'
  )
"""

SCOPE_LEGACY_SCHEDULES = """
UPDATE managed_pipeline_triggers AS t
SET config = (t.config - 'connector_id') || CASE
        WHEN t.config ? 'start_node_keys' OR t.config ? 'target_node_keys' THEN '{}'::jsonb
        ELSE coalesce(
            (
                SELECT jsonb_build_object(
                    'start_node_keys', jsonb_agg(n.node_key ORDER BY n.node_key)
                )
                FROM managed_pipeline_nodes AS n
                WHERE n.definition_id = t.definition_id
                  AND n.node_type = 'connector_sync'
                  AND n.config ->> 'connector_id' = t.config ->> 'connector_id'
                HAVING count(*) > 0
            ),
            '{}'::jsonb
        )
    END
WHERE t.trigger_type IN ('interval', 'cron') AND t.config ? 'connector_id'
"""


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            _BOUNDED + MOVE_UNMOVED_SCHEDULES,
            _BOUNDED + HOLD_UNMATCHED_SCHEDULES,
            _BOUNDED + SCOPE_LEGACY_SCHEDULES,
        ],
    )
    drop_index_concurrently(op, "ix_connector_configs_next_sync_at")
    execute_with_lock_retries(
        op,
        [
            _BOUNDED + "ALTER TABLE connector_configs "
            "DROP COLUMN IF EXISTS next_sync_at, "
            "DROP COLUMN IF EXISTS sync_interval_minutes, "
            "DROP COLUMN IF EXISTS auto_sync_enabled"
        ],
    )


def downgrade() -> None:
    # The columns come back empty: the schedules live on pipeline triggers,
    # which the previous release reads. Moved and re-scoped triggers stay.
    execute_with_lock_retries(
        op,
        [
            _BOUNDED + "ALTER TABLE connector_configs "
            "ADD COLUMN IF NOT EXISTS auto_sync_enabled boolean NOT NULL DEFAULT false, "
            "ADD COLUMN IF NOT EXISTS sync_interval_minutes integer, "
            "ADD COLUMN IF NOT EXISTS next_sync_at timestamptz",
        ],
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_connector_configs_next_sync_at "
        "ON connector_configs (next_sync_at) WHERE auto_sync_enabled = true"
    )
