"""Set-based document-origin ontology stress fixture lane."""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import BranchScopeViolation, current_project_branch_id
from backend.models.projects.projects import Project
from backend.modules.ontology.stress_fixture.relationships import (
    document_relationship_statement_steps,
)
from backend.modules.ontology.stress_fixture.sql import (
    STRESS_DOCUMENT_INSTITUTION,
    install_sql_helpers,
)
from backend.modules.ontology.stress_fixture.unstructured.executions import (
    document_entity_execution_statement_step,
)

DOCUMENT_PROJECTOR_ID = "ontology_stress_fixture:document:v1"
DOCUMENT_WRITE_SCOPE_PREFIX = "ontology_stress_fixture:document"


def materialize_unstructured_document_lane(
    session: Session,
    *,
    project: Project,
    config: Any,
    namespaces: dict[str, Any],
    progress_callback: Any = None,
) -> dict[str, Any]:
    """Materialize deterministic document-origin entity contributions at scale."""

    if current_project_branch_id() is not None:
        raise BranchScopeViolation(
            "ontology stress-fixture bulk SQL is Main-only and cannot run in a project branch"
        )

    hard_id_groups = int(getattr(config, "document_hard_id_groups", 0) or 0)
    ambiguous_groups = int(getattr(config, "document_ambiguous_groups", 0) or 0)
    documents_per_group = int(getattr(config, "document_duplicates", 1) or 1)
    mentions_per_document = int(getattr(config, "document_mentions_per_doc", 1) or 1)
    document_relationships = int(getattr(config, "document_relationships", 0) or 0)
    if hard_id_groups <= 0 and ambiguous_groups <= 0:
        return {
            "enabled": False,
            "hard_id_groups": 0,
            "ambiguous_groups": 0,
            "documents": 0,
            "entity_contributions": 0,
            "canonical_entities": 0,
            "identifier_claims": 0,
            "relationships": 0,
            "relationship_contributions": 0,
            "entity_asset_executions": 0,
            "stage_timings_sec": {},
        }

    params = {
        "tenant_id": project.tenant_id,
        "project_id": project.id,
        "batch_tag": config.batch_tag,
        "hard_id_groups": hard_id_groups,
        "ambiguous_groups": ambiguous_groups,
        "documents_per_group": documents_per_group,
        "mentions_per_document": mentions_per_document,
        "document_relationships": document_relationships,
        "ror_namespace_id": namespaces["ror_id"],
    }
    install_sql_helpers(session)
    stage_timings: dict[str, float] = {}
    for stage, sql in _statement_steps():
        started = time.perf_counter()
        _emit(progress_callback, stage=stage, status="started")
        session.execute(text(sql), params)
        stage_timings[stage] = round(time.perf_counter() - started, 3)
        _emit(
            progress_callback,
            stage=stage,
            status="completed",
            duration_sec=stage_timings[stage],
        )
    relationship_count = _document_relationship_count(session)
    source_document_count = (hard_id_groups + ambiguous_groups) * documents_per_group
    entity_contribution_count = (
        (hard_id_groups + ambiguous_groups) * documents_per_group * mentions_per_document
    )
    canonical_entity_count = hard_id_groups + ambiguous_groups * documents_per_group
    identifier_claim_count = hard_id_groups * documents_per_group * mentions_per_document
    return {
        "enabled": True,
        "entity_type": STRESS_DOCUMENT_INSTITUTION,
        "hard_id_groups": hard_id_groups,
        "ambiguous_groups": ambiguous_groups,
        "documents_per_group": documents_per_group,
        "mentions_per_document": mentions_per_document,
        "documents": source_document_count,
        "chunks": source_document_count,
        "canonical_entities": canonical_entity_count,
        "entity_contributions": entity_contribution_count,
        "entity_document_contributions": source_document_count + relationship_count * 2,
        "identifier_claims": identifier_claim_count,
        "relationships": relationship_count,
        "relationship_contributions": relationship_count,
        "entity_asset_executions": source_document_count + relationship_count,
        "stage_timings_sec": stage_timings,
    }


def expected_document_institution_count(config: Any) -> int:
    hard_id_groups = int(getattr(config, "document_hard_id_groups", 0) or 0)
    ambiguous_groups = int(getattr(config, "document_ambiguous_groups", 0) or 0)
    documents_per_group = int(getattr(config, "document_duplicates", 1) or 1)
    return hard_id_groups + ambiguous_groups * documents_per_group


def _statement_steps() -> tuple[tuple[str, str], ...]:
    return (
        ("drop_document_stage_tables", _drop_stage_sql()),
        ("stage_document_mentions", _stage_sql()),
        ("insert_documents", _insert_documents_sql()),
        ("insert_document_chunks", _insert_chunks_sql()),
        ("insert_document_entities", _insert_entities_sql()),
        ("insert_document_contributions", _insert_contributions_sql()),
        ("insert_document_contribution_claims", _insert_claims_sql()),
        ("insert_entity_document_contributions", _insert_entity_document_contributions_sql()),
        *document_relationship_statement_steps(),
        document_entity_execution_statement_step(),
    )


def _drop_stage_sql() -> str:
    return """
    DROP TABLE IF EXISTS stress_document_mentions;
    DROP TABLE IF EXISTS stress_document_entities;
    DROP TABLE IF EXISTS stress_document_edges;
    """


def _stage_sql() -> str:
    return f"""
    CREATE TEMP TABLE stress_document_mentions ON COMMIT DROP AS
    WITH groups AS (
      SELECT true AS hard_id_backed, g AS group_index
      FROM generate_series(1, :hard_id_groups) AS g
      UNION ALL
      SELECT false AS hard_id_backed, g AS group_index
      FROM generate_series(1, :ambiguous_groups) AS g
    ),
    documents AS (
      SELECT
        hard_id_backed,
        group_index,
        d AS document_index,
        pg_temp._stress_uuid(
          :project_id,
          :batch_tag,
          CASE
            WHEN hard_id_backed THEN 'stress_document_hard_doc'
            ELSE 'stress_document_amb_doc'
          END,
          ((group_index - 1) * :documents_per_group + d)::bigint
        ) AS document_id,
        pg_temp._stress_uuid(
          :project_id,
          :batch_tag,
          CASE
            WHEN hard_id_backed THEN 'stress_document_hard_chunk'
            ELSE 'stress_document_amb_chunk'
          END,
          ((group_index - 1) * :documents_per_group + d)::bigint
        ) AS chunk_id,
        CASE
          WHEN hard_id_backed THEN pg_temp._stress_uuid(
            :project_id,
            :batch_tag,
            'stress_document_hard_entity',
            group_index::bigint
          )
          ELSE pg_temp._stress_uuid(
            :project_id,
            :batch_tag,
            'stress_document_amb_entity',
            ((group_index - 1) * :documents_per_group + d)::bigint
          )
        END AS entity_id,
        CASE
          WHEN hard_id_backed THEN 'Document Verified Institute ' || lpad(group_index::text, 8, '0')
          ELSE 'Document Ambiguous Institute ' || lpad(((group_index - 1) % 25)::text, 4, '0')
        END AS entity_name,
        CASE WHEN hard_id_backed
          THEN 'https://ror.org/docstress' || lpad(group_index::text, 8, '0')
          ELSE NULL::text
        END AS ror_id
      FROM groups
      CROSS JOIN generate_series(1, :documents_per_group) AS d
    )
    SELECT
      document_id,
      chunk_id,
      entity_id,
      hard_id_backed,
      group_index,
      document_index,
      m AS mention_index,
      entity_name,
      ror_id,
      '{STRESS_DOCUMENT_INSTITUTION}' AS entity_type,
      jsonb_build_object('chunk_id', chunk_id::text) AS locator,
      CASE WHEN ror_id IS NULL
        THEN jsonb_build_object(
          'batch_tag', :batch_tag,
          'group_index', group_index,
          'document_index', document_index
        )
        ELSE jsonb_build_object(
          'batch_tag', :batch_tag,
          'group_index', group_index,
          'document_index', document_index,
          'ror_id', ror_id
        )
      END AS properties,
      'Document fixture evidence for ' || entity_name AS evidence_text
    FROM documents
    CROSS JOIN generate_series(1, :mentions_per_document) AS m
    """


def _insert_documents_sql() -> str:
    return """
    INSERT INTO documents (
      id, tenant_id, created_at, updated_at, title, source_path, mime_type,
      project_id, chunk_count, processing_status, kind
    )
    SELECT DISTINCT ON (document_id)
      document_id, :tenant_id, now(), now(),
      'Stress document ' || document_id::text,
      '/ontology-stress/' || :batch_tag || '/' || document_id::text || '.txt',
      'text/plain', :project_id, 1, 'complete', 'text'
    FROM stress_document_mentions
    ORDER BY document_id
    """


def _insert_chunks_sql() -> str:
    return """
    INSERT INTO document_chunks (
      id, tenant_id, created_at, updated_at, document_id, chunk_index, content,
      token_count, metadata_json
    )
    SELECT DISTINCT ON (document_id)
      chunk_id, :tenant_id, now(), now(), document_id, 0,
      'Stress document chunk mentioning ' || entity_name || '.', 6,
      jsonb_build_object('batch_tag', :batch_tag, 'stress_fixture', true)
    FROM stress_document_mentions
    ORDER BY document_id, chunk_id
    """


def _insert_entities_sql() -> str:
    return f"""
    INSERT INTO entities (
      id, tenant_id, created_at, updated_at, project_id, entity_type, canonical_name,
      aliases, properties, mention_count, source_documents, context_summary,
      source_asset_kind, source_asset_id, source_locator, output_locator, projector_id,
      write_scope, confidence, review_status
    )
    SELECT
      entity_id,
      :tenant_id,
      now(),
      now(),
      :project_id,
      '{STRESS_DOCUMENT_INSTITUTION}',
      min(entity_name),
      ARRAY[min(entity_name)]::varchar[],
      jsonb_strip_nulls(jsonb_build_object(
        'batch_tag', :batch_tag,
        'document_group_index', min(group_index),
        'ror_id', min(ror_id)
      )),
      count(*)::integer,
      array_agg(DISTINCT document_id::text ORDER BY document_id::text)::varchar[],
      'Generated document-origin ontology stress fixture entity.',
      'document',
      (array_agg(document_id ORDER BY document_id))[1],
      jsonb_build_object('chunk_id', (array_agg(chunk_id ORDER BY chunk_id))[1]::text),
      jsonb_build_object('entity_id', entity_id::text),
      '{DOCUMENT_PROJECTOR_ID}',
      '{DOCUMENT_WRITE_SCOPE_PREFIX}:' || :batch_tag,
      1.0,
      'accepted'
    FROM stress_document_mentions
    GROUP BY entity_id
    """


def _insert_contributions_sql() -> str:
    return f"""
    INSERT INTO ontology_entity_contributions (
      id, tenant_id, created_at, updated_at, project_id, source_asset_kind, source_asset_id,
      source_locator, contribution_key, extractor_id, entity_type, entity_name,
      entity_properties, evidence_text, evidence_locator, canonical_entity_id, status,
      output_locator, projector_id, write_scope, confidence, review_status
    )
    SELECT
      pg_temp._stress_uuid(
        :project_id,
        :batch_tag,
        'stress_document_contribution',
        row_number() OVER (ORDER BY document_id, entity_id, mention_index)::bigint
      ),
      :tenant_id,
      now(),
      now(),
      :project_id,
      'document',
      document_id,
      locator,
      'document:' || document_id::text || ':' || entity_id::text || ':' || mention_index::text,
      '{DOCUMENT_PROJECTOR_ID}',
      entity_type,
      entity_name,
      properties,
      evidence_text,
      locator,
      entity_id,
      'projected',
      jsonb_build_object('entity_id', entity_id::text),
      '{DOCUMENT_PROJECTOR_ID}',
      '{DOCUMENT_WRITE_SCOPE_PREFIX}:' || :batch_tag,
      1.0,
      'accepted'
    FROM stress_document_mentions
    """


def _insert_claims_sql() -> str:
    return f"""
    INSERT INTO entity_identifier_claims (
      id, tenant_id, created_at, updated_at, project_id, entity_id, entity_type_name,
      namespace_id, namespace_name, raw_value, normalized_value, source_asset_kind,
      source_asset_id, source_locator, ontology_entity_contribution_id, confidence,
      validation_status, metadata_json
    )
    SELECT
      gen_random_uuid(),
      :tenant_id,
      now(),
      now(),
      :project_id,
      c.canonical_entity_id,
      c.entity_type,
      :ror_namespace_id,
      'ror_id',
      m.ror_id,
      pg_temp._normalize_fixture_identifier('ror_id', m.ror_id),
      'document',
      c.source_asset_id,
      c.source_locator,
      c.id,
      1.0,
        'valid',
        jsonb_build_object(
          'source', 'ontology_stress_fixture.document',
          'projector_id', '{DOCUMENT_PROJECTOR_ID}',
          'batch_tag', :batch_tag
        )
    FROM ontology_entity_contributions c
    JOIN stress_document_mentions m
      ON m.document_id = c.source_asset_id
     AND m.entity_id = c.canonical_entity_id
     AND c.contribution_key = (
        'document:' || m.document_id::text || ':' ||
        m.entity_id::text || ':' || m.mention_index::text
     )
    WHERE c.project_id = :project_id
      AND c.source_asset_kind = 'document'
      AND c.write_scope = '{DOCUMENT_WRITE_SCOPE_PREFIX}:' || :batch_tag
      AND m.ror_id IS NOT NULL
    """


def _insert_entity_document_contributions_sql() -> str:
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
      document_id,
      entity_id,
      count(*)::integer,
      'document',
      document_id,
      jsonb_build_object('chunk_id', (array_agg(chunk_id ORDER BY chunk_id))[1]::text),
      jsonb_build_object('properties', jsonb_build_array('canonical_name')),
      '{DOCUMENT_PROJECTOR_ID}',
      '{DOCUMENT_WRITE_SCOPE_PREFIX}:' || :batch_tag,
      1.0,
      'accepted'
    FROM stress_document_mentions
    GROUP BY document_id, entity_id
    """


def _document_relationship_count(session: Session) -> int:
    row = session.execute(text("SELECT count(*)::bigint FROM stress_document_edges")).one()
    return int(row[0] or 0)


def _emit(
    progress_callback: Any,
    *,
    stage: str,
    status: str,
    duration_sec: float | None = None,
) -> None:
    if progress_callback is None:
        return
    payload: dict[str, Any] = {"stage": f"unstructured_document_fixture.{stage}", "status": status}
    if duration_sec is not None:
        payload["duration_sec"] = duration_sec
    progress_callback(payload)


__all__ = [
    "DOCUMENT_PROJECTOR_ID",
    "STRESS_DOCUMENT_INSTITUTION",
    "expected_document_institution_count",
    "materialize_unstructured_document_lane",
]
