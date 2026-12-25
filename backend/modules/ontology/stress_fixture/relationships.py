"""Document-origin relationship SQL for ontology stress fixtures."""

from __future__ import annotations

DOCUMENT_PROJECTOR_ID = "ontology_stress_fixture:document:v1"
DOCUMENT_WRITE_SCOPE_PREFIX = "ontology_stress_fixture:document"
DOCUMENT_RELATIONSHIP_TYPE = "stress_document_related_to"


def document_relationship_statement_steps() -> tuple[tuple[str, str], ...]:
    return (
        ("stage_document_relationship_entities", stage_document_relationship_entities_sql()),
        ("index_document_relationship_entities", index_document_relationship_entities_sql()),
        ("stage_document_relationships", stage_document_relationships_sql()),
        ("insert_document_relationship_documents", insert_document_relationship_documents_sql()),
        ("insert_document_relationship_chunks", insert_document_relationship_chunks_sql()),
        (
            "insert_document_relationship_endpoint_mentions",
            insert_document_relationship_endpoint_mentions_sql(),
        ),
        ("insert_document_relationships", insert_document_relationships_sql()),
        (
            "insert_document_relationship_contributions",
            insert_document_relationship_contributions_sql(),
        ),
    )


def stage_document_relationship_entities_sql() -> str:
    return """
    CREATE TEMP TABLE stress_document_entities ON COMMIT DROP AS
      SELECT
        entity_id,
        min(document_id::text)::uuid AS document_id,
        min(chunk_id::text)::uuid AS chunk_id,
        min(entity_name) AS entity_name,
        row_number() OVER (ORDER BY entity_id) AS entity_index
      FROM stress_document_mentions
      GROUP BY entity_id
    """


def index_document_relationship_entities_sql() -> str:
    return """
    CREATE UNIQUE INDEX stress_document_entities_entity_index_idx
      ON stress_document_entities (entity_index);
    ANALYZE stress_document_entities;
    """


def stage_document_relationships_sql() -> str:
    return f"""
    CREATE TEMP TABLE stress_document_edges ON COMMIT DROP AS
    WITH
    entity_stats AS (
      SELECT count(*)::bigint AS entity_count
      FROM stress_document_entities
    ),
    edges AS (
      SELECT
        g AS edge_index,
        ((g - 1) % entity_stats.entity_count) + 1 AS from_index,
        (
          ((g - 1) % entity_stats.entity_count)
          + ((g - 1) / entity_stats.entity_count)
          + 1
        ) % entity_stats.entity_count + 1 AS to_index
      FROM generate_series(1, :document_relationships) AS g
      CROSS JOIN entity_stats
      WHERE entity_stats.entity_count > 1
    )
    SELECT
      pg_temp._stress_uuid(
        :project_id,
        :batch_tag,
        'stress_document_relationship',
        edge_index::bigint
      ) AS relationship_id,
      pg_temp._stress_uuid(
        :project_id,
        :batch_tag,
        'stress_document_relationship_source_doc',
        edge_index::bigint
      ) AS relationship_document_id,
      pg_temp._stress_uuid(
        :project_id,
        :batch_tag,
        'stress_document_relationship_source_chunk',
        edge_index::bigint
      ) AS relationship_chunk_id,
      edge_index,
      from_entity.entity_id AS from_entity_id,
      to_entity.entity_id AS to_entity_id,
      '{DOCUMENT_RELATIONSHIP_TYPE}' AS relationship_type,
      pg_temp._stress_uuid(
        :project_id,
        :batch_tag,
        'stress_document_relationship_source_doc',
        edge_index::bigint
      ) AS source_asset_id,
      jsonb_build_object(
        'kind', 'document_declared_relationship',
        'edge_index', edge_index,
        'chunk_id', pg_temp._stress_uuid(
          :project_id,
          :batch_tag,
          'stress_document_relationship_source_chunk',
          edge_index::bigint
        )::text,
        'from_entity_id', from_entity.entity_id::text,
        'to_entity_id', to_entity.entity_id::text
      ) AS locator,
      'Document fixture relationship: ' || from_entity.entity_name ||
        ' related to ' || to_entity.entity_name || '.' AS evidence_summary
    FROM edges
    JOIN stress_document_entities from_entity
      ON from_entity.entity_index = edges.from_index
    JOIN stress_document_entities to_entity
      ON to_entity.entity_index = edges.to_index
    WHERE from_entity.entity_id != to_entity.entity_id
    """


def insert_document_relationship_documents_sql() -> str:
    return """
    INSERT INTO documents (
      id, tenant_id, created_at, updated_at, title, source_path, mime_type,
      project_id, chunk_count, processing_status, kind
    )
    SELECT
      relationship_document_id,
      :tenant_id,
      now(),
      now(),
      'Stress relationship document ' || edge_index::text,
      '/ontology-stress/' || :batch_tag || '/relationship-' || edge_index::text || '.txt',
      'text/plain',
      :project_id,
      1,
      'complete',
      'text'
    FROM stress_document_edges
    """


def insert_document_relationship_chunks_sql() -> str:
    return """
    INSERT INTO document_chunks (
      id, tenant_id, created_at, updated_at, document_id, chunk_index, content,
      token_count, metadata_json
    )
    SELECT
      relationship_chunk_id,
      :tenant_id,
      now(),
      now(),
      relationship_document_id,
      0,
      evidence_summary,
      12,
      jsonb_build_object(
        'batch_tag', :batch_tag,
        'stress_fixture', true,
        'relationship_edge_index', edge_index
      )
    FROM stress_document_edges
    """


def insert_document_relationship_endpoint_mentions_sql() -> str:
    return f"""
    INSERT INTO entity_document_contributions (
      id, tenant_id, created_at, updated_at, project_id, document_id, entity_id,
      mention_count, source_asset_kind, source_asset_id, source_locator,
      output_locator, projector_id, write_scope, confidence, review_status
    )
    SELECT
      gen_random_uuid(),
      :tenant_id,
      now(),
      now(),
      :project_id,
      relationship_document_id,
      endpoint.entity_id,
      1,
      'document',
      relationship_document_id,
      locator,
      jsonb_build_object('relationship_id', relationship_id::text),
      '{DOCUMENT_PROJECTOR_ID}',
      '{DOCUMENT_WRITE_SCOPE_PREFIX}:' || :batch_tag,
      1.0,
      'accepted'
    FROM stress_document_edges
    CROSS JOIN LATERAL (
      VALUES (from_entity_id), (to_entity_id)
    ) AS endpoint(entity_id)
    """


def insert_document_relationships_sql() -> str:
    return f"""
    INSERT INTO entity_relationships (
      id, tenant_id, created_at, updated_at, project_id, from_entity_id, to_entity_id,
      relationship_type, properties, source_asset_kind, source_asset_id, source_locator,
      output_locator, projector_id, write_scope, confidence, review_status
    )
    SELECT
      relationship_id,
      :tenant_id,
      now(),
      now(),
      :project_id,
      from_entity_id,
      to_entity_id,
      relationship_type,
      jsonb_build_object('batch_tag', :batch_tag, 'edge_index', edge_index),
      'document',
      source_asset_id,
      locator,
      NULL::jsonb,
      '{DOCUMENT_PROJECTOR_ID}',
      '{DOCUMENT_WRITE_SCOPE_PREFIX}:' || :batch_tag,
      1.0,
      'accepted'
    FROM stress_document_edges
    """


def insert_document_relationship_contributions_sql() -> str:
    return f"""
    INSERT INTO ontology_relationship_contributions (
      id, tenant_id, created_at, updated_at, project_id, source_asset_kind, source_asset_id,
      source_locator, contribution_key, relationship_type, relationship_properties,
      evidence_locator, evidence_summary, from_entity_id, to_entity_id, relationship_id,
      status, output_locator, projector_id, write_scope, confidence, review_status
    )
    SELECT
      relationship_id,
      :tenant_id,
      now(),
      now(),
      :project_id,
      'document',
      source_asset_id,
      locator,
      'document_relationship:' || relationship_type || ':' || edge_index::text,
      relationship_type,
      jsonb_build_object('batch_tag', :batch_tag),
      locator,
      evidence_summary,
      from_entity_id,
      to_entity_id,
      relationship_id,
      'active',
      NULL::jsonb,
      '{DOCUMENT_PROJECTOR_ID}',
      '{DOCUMENT_WRITE_SCOPE_PREFIX}:' || :batch_tag,
      1.0,
      'accepted'
    FROM stress_document_edges
    """


__all__ = [
    "DOCUMENT_PROJECTOR_ID",
    "DOCUMENT_RELATIONSHIP_TYPE",
    "DOCUMENT_WRITE_SCOPE_PREFIX",
    "document_relationship_statement_steps",
    "index_document_relationship_entities_sql",
    "insert_document_relationship_chunks_sql",
    "insert_document_relationship_documents_sql",
    "insert_document_relationship_endpoint_mentions_sql",
    "stage_document_relationship_entities_sql",
    "stage_document_relationships_sql",
]
