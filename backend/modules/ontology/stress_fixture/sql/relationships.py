"""Relationship insert SQL builders for generated ontology stress fixtures."""

from __future__ import annotations

from backend.modules.ontology.stress_fixture.sql.helpers import (
    PROJECTOR_ID,
    SOURCE_ASSET_KIND,
)


def relationship_stage_sql() -> str:
    return """
    CREATE TEMP TABLE stress_edges ON COMMIT DROP AS
    WITH edge_indexes AS (
      SELECT generate_series(1, :relationships) AS edge_index
    ),
    base AS (
      SELECT
        edge_index,
        ((edge_index - 1) % :author_groups) + 1 AS author_group,
        ((edge_index - 1) % :author_duplicates) + 1 AS author_variant,
        ((edge_index - 1) % :publication_groups) + 1 AS publication_group,
        ((edge_index - 1) % :publication_duplicates) + 1 AS publication_variant,
        ((edge_index - 1) % :institution_groups) + 1 AS institution_group,
        ((edge_index - 1) % :institution_duplicates) + 1 AS institution_variant
      FROM edge_indexes
    )
    SELECT pg_temp._stress_uuid(
             :project_id,
             :batch_tag,
             'stress_authored',
             b.edge_index::bigint
           ) AS relationship_id,
           b.edge_index, a.entity_id AS from_entity_id,
           p.entity_id AS to_entity_id, 'stress_authored' AS relationship_type,
           jsonb_build_object('edge_index', b.edge_index, 'kind', 'authored') AS locator
    FROM base b
    JOIN stress_authors a ON a.group_index = b.author_group AND a.variant_index = b.author_variant
    JOIN stress_publications p
      ON p.group_index = b.publication_group AND p.variant_index = b.publication_variant
    UNION ALL
    SELECT pg_temp._stress_uuid(
             :project_id,
             :batch_tag,
             'stress_affiliated_with',
             b.edge_index::bigint
           ),
           b.edge_index, a.entity_id, i.entity_id, 'stress_affiliated_with',
           jsonb_build_object('edge_index', b.edge_index, 'kind', 'affiliation')
    FROM base b
    JOIN stress_authors a ON a.group_index = b.author_group AND a.variant_index = b.author_variant
    JOIN stress_institutions i
      ON i.group_index = b.institution_group AND i.variant_index = b.institution_variant
    UNION ALL
    SELECT pg_temp._stress_uuid(
             :project_id,
             :batch_tag,
             'stress_published_by',
             b.edge_index::bigint
           ),
           b.edge_index, p.entity_id, i.entity_id, 'stress_published_by',
           jsonb_build_object('edge_index', b.edge_index, 'kind', 'publication_institution')
    FROM base b
    JOIN stress_publications p
      ON p.group_index = b.publication_group AND p.variant_index = b.publication_variant
    JOIN stress_institutions i
      ON i.group_index = b.institution_group AND i.variant_index = b.institution_variant
    """


def mention_relationship_stage_sql() -> str:
    return """
    CREATE TEMP TABLE stress_mention_edges ON COMMIT DROP AS
    SELECT
      pg_temp._stress_uuid(
        :project_id,
        :batch_tag,
        'stress_mentions',
        m.group_index::bigint
      ) AS relationship_id,
      m.group_index AS edge_index,
      a.entity_id AS from_entity_id,
      m.entity_id AS to_entity_id,
      'stress_mentions' AS relationship_type,
      jsonb_build_object('edge_index', m.group_index, 'kind', 'derived_mention') AS locator
    FROM stress_mentions m
    JOIN stress_authors a
      ON a.group_index = ((m.group_index - 1) % :author_groups) + 1
     AND a.variant_index = ((m.group_index - 1) % :author_duplicates) + 1
    """


def relationship_insert_sql(stage_table: str = "stress_edges") -> str:
    return f"""
    INSERT INTO entity_relationships (
      id, tenant_id, created_at, updated_at, project_id, from_entity_id, to_entity_id,
      relationship_type, properties, source_asset_kind, source_asset_id, source_locator,
      output_locator, projector_id, write_scope, confidence, review_status
    )
    SELECT
      relationship_id, :tenant_id, now(), now(), :project_id, from_entity_id, to_entity_id,
      relationship_type, jsonb_build_object('batch_tag', :batch_tag, 'edge_index', edge_index),
      '{SOURCE_ASSET_KIND}', :source_asset_id, locator,
      NULL::jsonb, '{PROJECTOR_ID}',
      :batch_tag, 1.0, 'accepted'
    FROM {stage_table}
    """


def relationship_contribution_insert_sql(stage_table: str = "stress_edges") -> str:
    return f"""
    INSERT INTO ontology_relationship_contributions (
      id, tenant_id, created_at, updated_at, project_id, source_asset_kind, source_asset_id,
      source_locator, contribution_key, relationship_type, relationship_properties,
      evidence_locator, evidence_summary, from_entity_id, to_entity_id, relationship_id,
      status, output_locator, projector_id, write_scope, confidence, review_status
    )
    SELECT
      relationship_id, :tenant_id, now(), now(), :project_id, '{SOURCE_ASSET_KIND}',
      :source_asset_id, NULL::jsonb,
      '{stage_table}:' || relationship_type || ':' || edge_index::text,
      relationship_type, jsonb_build_object('batch_tag', :batch_tag), locator,
      'Generated source-backed relationship fixture evidence.', from_entity_id, to_entity_id,
      relationship_id, 'active', NULL::jsonb,
      '{PROJECTOR_ID}', :batch_tag, 1.0, 'accepted'
    FROM {stage_table}
    """


__all__ = [
    "relationship_stage_sql",
    "mention_relationship_stage_sql",
    "relationship_insert_sql",
    "relationship_contribution_insert_sql",
]
