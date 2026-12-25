"""Pipelines own when connections sync: the schema they need, added alongside the old one.

Expand step, safe while the previous release still runs:

* ``connector_event`` joins the pipeline trigger types. Webhook events now start
  a run of a pipeline that listens for them.
* Webhook events record the pipeline run that claimed them, ingestion jobs record
  the pipeline run and step that started them, and a connection records the time
  its provider asked us to wait until.
* For each connection that receives webhooks, the oldest non-archived pipeline
  with an enabled sync step for it (Main first) gets a listening trigger,
  marked ``system_default`` so a downgrade removes only those. One listener per
  connection, on the pipeline that has synced it longest, which is the one
  events started until now; others react with an after-sync trigger.
* Schedules that still name a connection get its sync steps as explicit
  ``start_node_keys``; the label stays until 0784, after the old release is gone.
  A labelled schedule no step of its pipeline syncs the connection for is
  turned off: both releases would otherwise start the whole pipeline. It stays
  visible, off, for its owner to point at the steps it should start; a
  downgrade leaves it off.
* Indexes for the inbox lookups the event dispatcher and the connection page
  make. Pipeline triggers and nodes get no expression index on
  ``config ->> 'connector_id'``: both tables are row-secured for reads, and the
  planner cannot use an index on a non-leakproof expression for those reads.

While the previous release still runs it refuses to save a pipeline holding a
``connector_event`` trigger (an unknown type to it) and never fires one; those
pipelines save normally once every runtime is on this release.

The old schedule columns are dropped by 0784 once every runtime has converged.
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0783"
down_revision = "0782"
branch_labels = None
depends_on = None

_BOUNDED = "SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='30s'; "
_TYPES_BEFORE = (
    "'manual','interval','cron','connector_completion',"
    "'upstream_materialization','webhook','stream','backfill'"
)
_TYPES_AFTER = _TYPES_BEFORE + ",'connector_event'"
_LISTENING_TRIGGERS = """
    INSERT INTO managed_pipeline_triggers (
        id, tenant_id, project_id, project_branch_id, definition_id,
        trigger_key, trigger_type, display_name, config, enabled
    )
    SELECT DISTINCT ON (c.id)
        gen_random_uuid(), d.tenant_id, d.project_id, d.project_branch_id, d.id,
        'connector_events_' || replace(c.id::text, '-', ''),
        'connector_event',
        left('When ' || coalesce(nullif(c.display_name, ''), c.connector_type)
             || ' sends events', 256),
        jsonb_build_object('connector_id', c.id::text, 'system_default', true),
        true
    FROM managed_pipeline_definitions AS d
    JOIN managed_pipeline_nodes AS n
      ON n.definition_id = d.id
     AND n.node_type = 'connector_sync'
     AND n.enabled
    JOIN connector_configs AS c
      ON c.id::text = n.config ->> 'connector_id'
     AND c.project_id = d.project_id
     AND c.tenant_id IS NOT DISTINCT FROM d.tenant_id
    WHERE d.archived_at IS NULL
      AND c.id = ANY(CAST(:connector_ids AS uuid[]))
      AND NOT EXISTS (
          SELECT 1 FROM managed_pipeline_triggers AS existing
          WHERE existing.definition_id = d.id
            AND existing.project_branch_id IS NOT DISTINCT FROM d.project_branch_id
            AND (
                existing.trigger_key = 'connector_events_' || replace(c.id::text, '-', '')
                OR (
                    existing.trigger_type = 'connector_event'
                    AND existing.config ->> 'connector_id' = c.id::text
                )
            )
      )
    ORDER BY c.id, d.project_branch_id NULLS FIRST, d.created_at, d.id
"""

# Schedules moved off connections carry ``connector_id`` and start at that
# connection's sync steps. The previous release reads ``start_node_keys`` before
# it infers from ``connector_id``, so writing the steps here keeps every such
# schedule scoped on both releases while the label stays for the old one.
SCOPE_LEGACY_SCHEDULES = """
UPDATE managed_pipeline_triggers AS t
SET config = t.config || jsonb_build_object('start_node_keys', scope.keys)
FROM (
    SELECT tr.id, jsonb_agg(n.node_key ORDER BY n.node_key) AS keys
    FROM managed_pipeline_triggers AS tr
    JOIN managed_pipeline_nodes AS n
      ON n.definition_id = tr.definition_id
     AND n.node_type = 'connector_sync'
     AND n.config ->> 'connector_id' = tr.config ->> 'connector_id'
    WHERE tr.trigger_type IN ('interval', 'cron')
      AND tr.config ? 'connector_id'
      AND NOT (tr.config ? 'start_node_keys' OR tr.config ? 'target_node_keys')
    GROUP BY tr.id
) AS scope
WHERE t.id = scope.id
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


def _webhook_connector_ids() -> list[str]:
    """Connections that receive webhooks, decided by each source exactly as the app does."""
    from backend.core.connectors.sources import SourceRegistry
    from backend.core.connectors.sources.registry import SourceRegistryError

    rows = op.get_bind().execute(
        sa.text("SELECT id::text, connector_type, config_json FROM connector_configs")
    )
    receiving: list[str] = []
    for connector_id, connector_type, config in rows:
        try:
            source = SourceRegistry.get(connector_type)
        except SourceRegistryError:
            continue
        if source.receives_webhooks(config or {}):
            receiving.append(connector_id)
    return receiving


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            _BOUNDED + "ALTER TABLE managed_pipeline_triggers "
            "DROP CONSTRAINT IF EXISTS ck_managed_pipeline_trigger_type, "
            "ADD CONSTRAINT ck_managed_pipeline_trigger_type "
            f"CHECK (trigger_type IN ({_TYPES_AFTER})) NOT VALID",
            _BOUNDED + "ALTER TABLE managed_pipeline_triggers "
            "VALIDATE CONSTRAINT ck_managed_pipeline_trigger_type",
            _BOUNDED + "ALTER TABLE connector_webhook_events "
            "ADD COLUMN IF NOT EXISTS pipeline_run_id uuid",
            _BOUNDED + "ALTER TABLE ingestion_jobs "
            "ADD COLUMN IF NOT EXISTS pipeline_run_id uuid, "
            "ADD COLUMN IF NOT EXISTS pipeline_node_key varchar(128)",
            _BOUNDED + "ALTER TABLE connector_configs "
            "ADD COLUMN IF NOT EXISTS retry_not_before timestamptz",
        ],
    )
    execute_with_lock_retries(
        op, [_BOUNDED + SCOPE_LEGACY_SCHEDULES, _BOUNDED + HOLD_UNMATCHED_SCHEDULES]
    )
    connector_ids = _webhook_connector_ids()
    if connector_ids:
        op.get_bind().execute(sa.text(_LISTENING_TRIGGERS), {"connector_ids": connector_ids})
    for index_name, table, columns, where, fragments in _INDEXES:
        ensure_index_concurrently(
            op,
            index_name=index_name,
            table_name=table,
            columns=columns,
            where=sa.text(where),
            expected_fragments=fragments,
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        )


_INDEXES = [
    (
        "ix_connector_webhook_events_unclaimed",
        "connector_webhook_events",
        [sa.text("connector_id"), sa.text("received_at")],
        "job_id IS NULL AND pipeline_run_id IS NULL AND processed_at IS NULL",
        ("connector_id", "received_at", "pipeline_run_id is null"),
    ),
    (
        "ix_connector_webhook_events_pipeline_run",
        "connector_webhook_events",
        [sa.text("pipeline_run_id")],
        "pipeline_run_id IS NOT NULL",
        ("pipeline_run_id",),
    ),
]


def downgrade() -> None:
    for index_name, *_ in reversed(_INDEXES):
        drop_index_concurrently(op, index_name)
    execute_with_lock_retries(
        op,
        [
            # Only the listening triggers this migration added. Ones a person
            # created stay (NOT VALID keeps existing rows); the previous release
            # never fires them and refuses to save a pipeline holding one.
            _BOUNDED + "DELETE FROM managed_pipeline_triggers "
            "WHERE trigger_type = 'connector_event' "
            "AND (config ->> 'system_default')::boolean IS TRUE",
            _BOUNDED + "ALTER TABLE managed_pipeline_triggers "
            "DROP CONSTRAINT IF EXISTS ck_managed_pipeline_trigger_type, "
            "ADD CONSTRAINT ck_managed_pipeline_trigger_type "
            f"CHECK (trigger_type IN ({_TYPES_BEFORE})) NOT VALID",
            _BOUNDED + "ALTER TABLE connector_configs DROP COLUMN IF EXISTS retry_not_before",
            _BOUNDED + "ALTER TABLE ingestion_jobs "
            "DROP COLUMN IF EXISTS pipeline_node_key, "
            "DROP COLUMN IF EXISTS pipeline_run_id",
            _BOUNDED + "ALTER TABLE connector_webhook_events DROP COLUMN IF EXISTS pipeline_run_id",
        ],
    )
