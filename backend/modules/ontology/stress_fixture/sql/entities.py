"""Entity/claim insert SQL builders for generated ontology stress fixtures."""

from __future__ import annotations

from backend.modules.ontology.stress_fixture.sql.helpers import (
    PROJECTOR_ID,
    SOURCE_ASSET_KIND,
)


def entity_insert_sql(stage_table: str, entity_type: str) -> str:
    return f"""
    INSERT INTO entities (
      id, tenant_id, created_at, updated_at, project_id, entity_type, canonical_name,
      aliases, properties, mention_count, source_documents, context_summary,
      source_asset_kind, source_asset_id, source_locator, output_locator, projector_id,
      write_scope, confidence, review_status
    )
    SELECT
      entity_id, :tenant_id, now(), now(), :project_id, '{entity_type}', name,
      ARRAY[name]::varchar[], properties, mention_count,
      ARRAY['stress-fixture:' || :batch_tag]::varchar[],
      'Generated ontology stress fixture row.',
      '{SOURCE_ASSET_KIND}', :source_asset_id, locator,
      jsonb_build_object('entity_id', entity_id::text), '{PROJECTOR_ID}', :batch_tag, 1.0,
      'accepted'
    FROM {stage_table}
    """


def entity_contribution_insert_sql(stage_table: str) -> str:
    return f"""
    INSERT INTO ontology_entity_contributions (
      id, tenant_id, created_at, updated_at, project_id, source_asset_kind, source_asset_id,
      source_locator, contribution_key, extractor_id, entity_type, entity_name,
      entity_properties, evidence_text, evidence_locator, canonical_entity_id, status,
      output_locator, projector_id, write_scope, confidence, review_status
    )
    SELECT
      gen_random_uuid(), :tenant_id, now(), now(), :project_id, '{SOURCE_ASSET_KIND}',
      :source_asset_id, locator, '{stage_table}:' || entity_id::text, '{PROJECTOR_ID}',
      e.entity_type, s.name, s.properties, 'Generated source-backed fixture evidence.',
      locator, s.entity_id, 'projected', jsonb_build_object('entity_id', s.entity_id::text),
      '{PROJECTOR_ID}', :batch_tag, 1.0, 'accepted'
    FROM {stage_table} s
    JOIN entities e ON e.id = s.entity_id
    """


def identifier_claim_insert_sql(
    stage_table: str,
    namespace: str,
    namespace_param: str,
    *,
    identifier_column: str = "identifier",
) -> str:
    return f"""
    INSERT INTO entity_identifier_claims (
      id, tenant_id, created_at, updated_at, project_id, entity_id, entity_type_name,
      namespace_id, namespace_name, raw_value, normalized_value, source_asset_kind,
      source_asset_id, source_locator, confidence, validation_status, metadata_json
    )
    SELECT
      gen_random_uuid(), :tenant_id, now(), now(), :project_id, s.entity_id, e.entity_type,
      :{namespace_param}, '{namespace}', s.{identifier_column},
      pg_temp._normalize_fixture_identifier('{namespace}', s.{identifier_column}),
      '{SOURCE_ASSET_KIND}', :source_asset_id, s.locator, 1.0, 'valid',
      jsonb_build_object('batch_tag', :batch_tag, 'fixture_source', '{stage_table}')
    FROM {stage_table} s
    JOIN entities e ON e.id = s.entity_id
    WHERE s.{identifier_column} IS NOT NULL
    """


__all__ = [
    "entity_insert_sql",
    "entity_contribution_insert_sql",
    "identifier_claim_insert_sql",
]
