"""Asset execution rows for document-origin ontology stress fixtures."""

from __future__ import annotations


def document_entity_execution_statement_step() -> tuple[str, str]:
    return ("insert_document_entity_asset_executions", _insert_asset_executions_sql())


def entity_asset_execution_count_sql() -> str:
    return """
      (
        SELECT count(*)
        FROM asset_graph_executions e
        JOIN documents d
          ON d.id::text = e.partition_key
        WHERE d.project_id = :project_id
          AND ((:tenant_id IS NULL AND d.tenant_id IS NULL) OR d.tenant_id = :tenant_id)
          AND d.source_path LIKE '/ontology-stress/' || :batch_tag || '/%'
          AND e.asset_key = 'entities'
          AND e.status = 'succeeded'
      )::bigint AS entity_asset_executions
    """


def _insert_asset_executions_sql() -> str:
    return """
    INSERT INTO asset_graph_executions (
      id, tenant_id, created_at, updated_at, asset_key, partition_key,
      dedupe_key, status, attempts, max_attempts, source, last_started_at,
      last_finished_at, last_trigger_event_at, next_attempt_at
    )
    SELECT
      gen_random_uuid(),
      :tenant_id,
      now(),
      now(),
      'entities',
      d.id::text,
      concat_ws(
        E'\x1f', coalesce(CAST(:tenant_id AS text), 'legacy'),
        'main', 'entities', d.id::text
      ),
      'succeeded',
      1,
      3,
      'ontology_stress_fixture',
      now(),
      now(),
      now(),
      now()
    FROM documents d
    WHERE d.project_id = :project_id
      AND ((:tenant_id IS NULL AND d.tenant_id IS NULL) OR d.tenant_id = :tenant_id)
      AND d.source_path LIKE '/ontology-stress/' || :batch_tag || '/%'
      AND d.processing_status = 'complete'
      AND d.kind = 'text'
      AND d.chunk_count > 0
    ON CONFLICT ON CONSTRAINT uq_asset_graph_execution_dedupe_key DO UPDATE
    SET status = 'succeeded',
        attempts = greatest(asset_graph_executions.attempts, 1),
        source = 'ontology_stress_fixture',
        last_error = NULL,
        last_started_at = excluded.last_started_at,
        last_finished_at = excluded.last_finished_at,
        last_trigger_event_at = excluded.last_trigger_event_at,
        next_attempt_at = excluded.next_attempt_at,
        dead_lettered_at = NULL,
        updated_at = excluded.updated_at
    """


__all__ = [
    "document_entity_execution_statement_step",
    "entity_asset_execution_count_sql",
]
