"""SQL text and column definitions for candidate-decision persistence."""

from __future__ import annotations

from sqlalchemy import text

from backend.core.ontology.branch_visibility import (
    branch_owned_sql,
    main_owned_sql,
    same_scope_sql,
)
from backend.models.knowledge.entity_resolution_decisions import human_decision_sql

_CREATE_CANDIDATE_INPUT_TABLE_SQL = """
CREATE TEMP TABLE IF NOT EXISTS tmp_entity_resolution_candidate_inputs (
    id uuid NOT NULL,
    run_id uuid NOT NULL,
    tenant_id uuid NULL,
    project_id uuid NOT NULL,
    entity_type_name text NOT NULL,
    pair_key text NOT NULL,
    source_entity_id uuid NULL,
    candidate_entity_id uuid NULL,
    source_kind text NOT NULL,
    score double precision NOT NULL,
    action text NOT NULL,
    explanation text NOT NULL,
    evidence jsonb NOT NULL
) ON COMMIT DROP
"""

_TRUNCATE_CANDIDATE_INPUT_TABLE_SQL = "TRUNCATE tmp_entity_resolution_candidate_inputs"
_ANALYZE_CANDIDATE_INPUT_TABLE_SQL = "ANALYZE tmp_entity_resolution_candidate_inputs"

_INSERT_CANDIDATE_INPUT_SQL = """
INSERT INTO tmp_entity_resolution_candidate_inputs (
    id,
    run_id,
    tenant_id,
    project_id,
    entity_type_name,
    pair_key,
    source_entity_id,
    candidate_entity_id,
    source_kind,
    score,
    action,
    explanation,
    evidence
) VALUES (
    :id,
    :run_id,
    :tenant_id,
    :project_id,
    :entity_type_name,
    :pair_key,
    :source_entity_id,
    :candidate_entity_id,
    :source_kind,
    :score,
    :action,
    :explanation,
    CAST(:evidence AS jsonb)
)
"""

_UPSERT_DECISIONS_SQL = f"""
WITH raw_desired AS (
    SELECT
        c.id AS candidate_id,
        c.tenant_id,
        c.project_id,
        c.entity_type_name,
        c.pair_key,
        c.source_entity_id,
        c.candidate_entity_id,
        c.source_kind,
        c.score,
        c.action,
        c.explanation,
        c.evidence,
        CASE
            WHEN c.action = :auto_action AND :apply_auto_merge THEN :accepted_status
            WHEN c.action = :cannot_link_action THEN :rejected_status
            ELSE :proposed_status
        END AS desired_status,
        CASE
            WHEN c.action = :auto_action THEN :apply_auto_merge
            -- Automated distinct verdicts are terminal for this immutable
            -- contract, but they are not operator-protected promises. Contract
            -- changes must be allowed to reconsider them.
            WHEN c.action = :cannot_link_action THEN false
            ELSE false
        END AS desired_protected,
        CASE
            WHEN c.action = :auto_action AND :apply_auto_merge THEN c.source_entity_id
            ELSE NULL::uuid
        END AS winner_entity_id,
        CASE
            WHEN c.action = :auto_action AND :apply_auto_merge THEN c.candidate_entity_id
            ELSE NULL::uuid
        END AS retired_entity_id,
        CASE
            WHEN c.action = :auto_action AND :apply_auto_merge THEN c.explanation
            WHEN c.action = :cannot_link_action THEN c.explanation
            ELSE NULL::text
        END AS decision_note,
        CASE
            WHEN c.action = :cannot_link_action THEN 0
            WHEN c.action = :auto_action THEN 1
            ELSE 2
        END AS action_rank
    FROM tmp_entity_resolution_candidate_inputs c
    WHERE c.run_id = :run_id
      AND c.project_id = :project_id
      AND c.entity_type_name = :entity_type_name
      AND ((:tenant_id IS NULL AND c.tenant_id IS NULL) OR c.tenant_id = :tenant_id)
      AND c.action IN (:auto_action, :cannot_link_action, :review_action)
),
desired AS NOT MATERIALIZED (
    SELECT DISTINCT ON (raw_desired.pair_key)
        raw_desired.*
    FROM raw_desired
    ORDER BY
        raw_desired.pair_key,
        raw_desired.action_rank,
        raw_desired.score DESC,
        raw_desired.source_kind,
        raw_desired.candidate_id
),
reusable_same_cycle_rejections AS (
    SELECT
        desired.pair_key,
        decision.id AS decision_id
    FROM desired
    JOIN entity_resolution_decisions decision
      ON decision.project_id = desired.project_id
     AND decision.tenant_id IS NOT DISTINCT FROM desired.tenant_id
     AND decision.entity_type_name = desired.entity_type_name
     AND decision.pair_key = desired.pair_key
     AND {
    same_scope_sql(
        "decision.project_branch_id",
        ":project_branch_id",
        left_table="entity_resolution_decisions",
    )
}
    JOIN entity_resolution_runs source_run
      ON source_run.id = decision.resolution_run_id
     AND source_run.project_id = desired.project_id
     AND source_run.tenant_id IS NOT DISTINCT FROM desired.tenant_id
     AND {
    same_scope_sql(
        "source_run.project_branch_id",
        ":project_branch_id",
        left_table="entity_resolution_runs",
    )
}
    JOIN entity_resolution_runs current_run
      ON current_run.id = :run_id
     AND current_run.project_id = desired.project_id
     AND current_run.tenant_id IS NOT DISTINCT FROM desired.tenant_id
     AND {
    same_scope_sql(
        "current_run.project_branch_id",
        ":project_branch_id",
        left_table="entity_resolution_runs",
    )
}
    WHERE desired.desired_status = :rejected_status
      AND decision.status = :rejected_status
      AND decision.protected IS FALSE
      AND decision.resolution_disposition = 'auto_applied'
      AND source_run.status != 'completed'
      AND source_run.contract_id = current_run.contract_id
      AND source_run.contract_version = current_run.contract_version
      AND NULLIF(
            current_run.metadata_json #>> '{{resolution_cycle,cycle_run_id}}',
            ''
          ) IS NOT NULL
      AND source_run.metadata_json #>> '{{resolution_cycle,cycle_run_id}}' =
          current_run.metadata_json #>> '{{resolution_cycle,cycle_run_id}}'
      AND source_run.metadata_json ->> 'evaluation_graph_revision_id'
          IS NOT DISTINCT FROM
          current_run.metadata_json ->> 'evaluation_graph_revision_id'
      AND decision.source_entity_id = desired.source_entity_id
      AND decision.candidate_entity_id = desired.candidate_entity_id
      AND decision.source_kind = desired.source_kind
      AND decision.decision_note IS NOT DISTINCT FROM desired.explanation
      AND decision.predicted_outcome IS NOT DISTINCT FROM
          NULLIF(desired.evidence->>'outcome', '')
      AND decision.predicted_confidence IS NOT DISTINCT FROM desired.score
      AND decision.prediction_metadata IS NOT DISTINCT FROM desired.evidence
),
prepared AS (
    SELECT
        desired.*,
        CASE
            WHEN source_entity.id IS NULL THEN '{{}}'::jsonb
            WHEN desired.action = :review_action
              OR (desired.action = :auto_action AND :apply_auto_merge = false)
            THEN jsonb_build_object(
                'id', source_entity.id::text,
                'entity_type', source_entity.entity_type,
                'canonical_name', source_entity.canonical_name,
                'aliases', COALESCE(to_jsonb(source_entity.aliases), '[]'::jsonb),
                'properties', COALESCE(source_entity.properties::jsonb, '{{}}'::jsonb),
                'mention_count', source_entity.mention_count,
                'source_documents',
                    COALESCE(to_jsonb(source_entity.source_documents), '[]'::jsonb)
            )
            ELSE jsonb_build_object(
                'id', source_entity.id::text,
                'entity_type', source_entity.entity_type,
                'canonical_name', source_entity.canonical_name,
                'aliases', COALESCE(to_jsonb(source_entity.aliases), '[]'::jsonb),
                'mention_count', source_entity.mention_count
            )
        END AS source_entity_snapshot,
        CASE
            WHEN candidate_entity.id IS NULL THEN '{{}}'::jsonb
            WHEN desired.action = :review_action
              OR (desired.action = :auto_action AND :apply_auto_merge = false)
            THEN jsonb_build_object(
                'id', candidate_entity.id::text,
                'entity_type', candidate_entity.entity_type,
                'canonical_name', candidate_entity.canonical_name,
                'aliases', COALESCE(to_jsonb(candidate_entity.aliases), '[]'::jsonb),
                'properties', COALESCE(candidate_entity.properties::jsonb, '{{}}'::jsonb),
                'mention_count', candidate_entity.mention_count,
                'source_documents',
                    COALESCE(to_jsonb(candidate_entity.source_documents), '[]'::jsonb)
            )
            ELSE jsonb_build_object(
                'id', candidate_entity.id::text,
                'entity_type', candidate_entity.entity_type,
                'canonical_name', candidate_entity.canonical_name,
                'aliases', COALESCE(to_jsonb(candidate_entity.aliases), '[]'::jsonb),
                'mention_count', candidate_entity.mention_count
            )
        END AS candidate_entity_snapshot,
        -- Categorical adjudication: the label is the OUTCOME (what the
        -- reviewer needs), never the deleted Splink engine's score name.
        COALESCE(
            desired.evidence->>'namespace',
            desired.evidence->>'outcome',
            'adjudication'
        ) AS evidence_label,
        left(
            COALESCE(
                desired.evidence->>'normalized_value',
                NULLIF(desired.evidence->>'rationale', ''),
                desired.evidence->>'confidence',
                desired.score::text
            ),
            2048
        ) AS evidence_value
    FROM desired
    LEFT JOIN entities source_entity
      ON source_entity.id = desired.source_entity_id
     AND source_entity.project_id = desired.project_id
     AND ((:tenant_id IS NULL AND source_entity.tenant_id IS NULL)
          OR source_entity.tenant_id = :tenant_id)
     AND (
          {main_owned_sql("source_entity", table="entities")}
          OR {branch_owned_sql("source_entity", table="entities")}
     )
    LEFT JOIN entities candidate_entity
      ON candidate_entity.id = desired.candidate_entity_id
     AND candidate_entity.project_id = desired.project_id
     AND ((:tenant_id IS NULL AND candidate_entity.tenant_id IS NULL)
          OR candidate_entity.tenant_id = :tenant_id)
     AND (
          {main_owned_sql("candidate_entity", table="entities")}
          OR {branch_owned_sql("candidate_entity", table="entities")}
     )
    -- A concurrent operator repair can retire either endpoint while the
    -- run is still scoring; inserting a decision for a retired entity
    -- would violate the entities FK. The pair is moot, so skip it here —
    -- the existence check and the insert share one statement snapshot.
    WHERE source_entity.id IS NOT NULL
      AND candidate_entity.id IS NOT NULL
      -- Checkpoint retries must still link the durable decision to the replayed
      -- candidate, but rewriting an identical automated rejection would create
      -- hundreds of thousands of dead tuples and equivalent WAL per shard.
      AND NOT EXISTS (
          SELECT 1
          FROM reusable_same_cycle_rejections reusable
          WHERE reusable.pair_key = desired.pair_key
      )
      -- A person's decision governs its pair in every keyspace: a '*' run must
      -- not write a twin beside a concrete-type human decision, or the reverse.
      -- The same-keyspace row is guarded by the conflict clause below; the
      -- database refuses either kind of twin (HUMAN_PAIR_GUARD).
      AND NOT EXISTS (
          SELECT 1
          FROM entity_resolution_decisions human
          WHERE human.project_id = desired.project_id
            AND human.tenant_id IS NOT DISTINCT FROM desired.tenant_id
            AND human.pair_key = desired.pair_key
            AND human.entity_type_name <> desired.entity_type_name
            AND {
    same_scope_sql(
        "human.project_branch_id",
        ":project_branch_id",
        left_table="entity_resolution_decisions",
    )
}
            AND {human_decision_sql("human")}
      )
),
upserted AS (
    INSERT INTO entity_resolution_decisions (
        id,
        tenant_id,
        created_at,
        updated_at,
        project_id,
        project_branch_id,
        entity_type_name,
        pair_key,
        source_entity_id,
        candidate_entity_id,
        source_entity_snapshot,
        candidate_entity_snapshot,
        source_kind,
        evidence_label,
        evidence_value,
        status,
        protected,
        resolution_run_id,
        proposed_by_run_id,
        proposed_by_run_node_id,
        winner_entity_id,
        retired_entity_id,
        decided_by,
        decided_at,
        decision_note,
        predicted_outcome,
        predicted_confidence,
        prediction_metadata,
        resolved_outcome,
        resolution_disposition
    )
    SELECT
        gen_random_uuid(),
        prepared.tenant_id,
        :timestamp,
        :timestamp,
        prepared.project_id,
        :project_branch_id,
        prepared.entity_type_name,
        prepared.pair_key,
        prepared.source_entity_id,
        prepared.candidate_entity_id,
        prepared.source_entity_snapshot,
        prepared.candidate_entity_snapshot,
        prepared.source_kind,
        prepared.evidence_label,
        prepared.evidence_value,
        prepared.desired_status,
        prepared.desired_protected,
        :run_id,
        NULL::uuid,
        NULL::uuid,
        prepared.winner_entity_id,
        prepared.retired_entity_id,
        CASE
            WHEN prepared.desired_status != :proposed_status THEN CAST(:actor_id AS uuid)
            ELSE NULL::uuid
        END,
        CASE
            WHEN prepared.desired_status != :proposed_status THEN :timestamp
            ELSE NULL::timestamptz
        END,
        prepared.decision_note,
        NULLIF(prepared.evidence->>'outcome', ''),
        prepared.score,
        prepared.evidence,
        CASE
            WHEN prepared.desired_status = :accepted_status THEN 'same_entity'
            WHEN prepared.desired_status = :rejected_status THEN 'distinct'
            ELSE NULL::text
        END,
        CASE
            WHEN prepared.desired_status != :proposed_status THEN 'auto_applied'
            ELSE NULL::text
        END
    FROM prepared
    ON CONFLICT (
        tenant_id,
        project_id,
        project_branch_id,
        entity_type_name,
        pair_key
    )
    DO UPDATE SET
        updated_at = EXCLUDED.updated_at,
        status = EXCLUDED.status,
        protected = EXCLUDED.protected,
        decided_by = EXCLUDED.decided_by,
        decided_at = EXCLUDED.decided_at,
        decision_note = EXCLUDED.decision_note,
        resolution_run_id = EXCLUDED.resolution_run_id,
        winner_entity_id = EXCLUDED.winner_entity_id,
        retired_entity_id = EXCLUDED.retired_entity_id,
        source_entity_snapshot = EXCLUDED.source_entity_snapshot,
        candidate_entity_snapshot = EXCLUDED.candidate_entity_snapshot,
        source_kind = EXCLUDED.source_kind,
        evidence_label = EXCLUDED.evidence_label,
        evidence_value = EXCLUDED.evidence_value,
        predicted_outcome = EXCLUDED.predicted_outcome,
        predicted_confidence = EXCLUDED.predicted_confidence,
        prediction_metadata = EXCLUDED.prediction_metadata,
        resolved_outcome = EXCLUDED.resolved_outcome,
        resolution_disposition = EXCLUDED.resolution_disposition
    WHERE (
        entity_resolution_decisions.status != :accepted_status
        OR (
            entity_resolution_decisions.source_kind LIKE 'learned_%'
            AND entity_resolution_decisions.resolution_run_id IS NOT NULL
            AND NOT EXISTS (
                WITH RECURSIVE active_revision_lineage AS (
                    SELECT
                        revision.id,
                        revision.parent_revision_id,
                        revision.source_run_id
                    FROM entity_graph_revisions revision
                    WHERE revision.project_id = entity_resolution_decisions.project_id
                      AND revision.tenant_id IS NOT DISTINCT FROM
                          entity_resolution_decisions.tenant_id
                      AND {
    same_scope_sql(
        "revision.project_branch_id",
        ":project_branch_id",
        left_table="entity_graph_revisions",
    )
}
                      AND revision.status = 'active'
                    UNION ALL
                    SELECT
                        parent.id,
                        parent.parent_revision_id,
                        parent.source_run_id
                    FROM entity_graph_revisions parent
                    JOIN active_revision_lineage child
                      ON child.parent_revision_id = parent.id
                    WHERE parent.project_id = entity_resolution_decisions.project_id
                      AND parent.tenant_id IS NOT DISTINCT FROM
                          entity_resolution_decisions.tenant_id
                      AND {
    same_scope_sql(
        "parent.project_branch_id",
        ":project_branch_id",
        left_table="entity_graph_revisions",
    )
}
                )
                SELECT 1
                FROM active_revision_lineage
                WHERE active_revision_lineage.source_run_id =
                    entity_resolution_decisions.resolution_run_id
            )
        )
    )
      -- A person's merge or cannot-link is never overwritten by a run.
      AND NOT {human_decision_sql("entity_resolution_decisions")}
    RETURNING pair_key, id AS decision_id
)
INSERT INTO tmp_entity_resolution_decision_links (pair_key, decision_id)
SELECT upserted.pair_key, upserted.decision_id
FROM upserted
UNION ALL
SELECT reusable.pair_key, reusable.decision_id
FROM reusable_same_cycle_rejections reusable
ON CONFLICT (pair_key) DO UPDATE SET decision_id = EXCLUDED.decision_id
"""

_UPSERT_DECISIONS_STATEMENT = text(_UPSERT_DECISIONS_SQL)

_CANDIDATE_INPUT_COLUMNS = [
    "id",
    "run_id",
    "tenant_id",
    "project_id",
    "entity_type_name",
    "pair_key",
    "source_entity_id",
    "candidate_entity_id",
    "source_kind",
    "score",
    "action",
    "explanation",
    "evidence",
]
