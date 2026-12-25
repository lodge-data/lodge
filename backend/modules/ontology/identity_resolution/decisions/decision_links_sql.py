"""SQL that links a run's candidates to the decisions that govern their pairs."""

from __future__ import annotations

from sqlalchemy import text

from backend.core.ontology.branch_visibility import (
    branch_owned_sql,
    main_owned_sql,
    same_scope_sql,
)
from backend.models.knowledge.entity_resolution_decisions import (
    governs_keyspace_sql,
    human_decision_sql,
)

_CREATE_DECISION_LINK_TABLE_SQL = """
CREATE TEMP TABLE IF NOT EXISTS tmp_entity_resolution_decision_links (
    pair_key text PRIMARY KEY,
    decision_id uuid NOT NULL
) ON COMMIT DROP
"""

_TRUNCATE_DECISION_LINK_TABLE_SQL = "TRUNCATE tmp_entity_resolution_decision_links"

_LINK_EXISTING_TERMINAL_DECISIONS_SQL = f"""
WITH desired_pair_keys AS (
    SELECT DISTINCT c.pair_key
    FROM tmp_entity_resolution_candidate_inputs c
    WHERE c.run_id = :run_id
      AND c.project_id = :project_id
      AND c.entity_type_name = :entity_type_name
      AND ((:tenant_id IS NULL AND c.tenant_id IS NULL) OR c.tenant_id = :tenant_id)
      AND c.action IN (:auto_action, :cannot_link_action, :review_action)
)
INSERT INTO tmp_entity_resolution_decision_links (pair_key, decision_id)
SELECT decision.pair_key, decision.id
FROM entity_resolution_decisions decision
JOIN desired_pair_keys desired ON desired.pair_key = decision.pair_key
WHERE decision.project_id = :project_id
  AND {
    same_scope_sql(
        "decision.project_branch_id",
        ":project_branch_id",
        left_table="entity_resolution_decisions",
    )
}
  -- The upsert skips a pair a person decided in the other keyspace; the
  -- candidate links to that governing decision, ranked first.
  AND {governs_keyspace_sql("decision", ":entity_type_name")}
  AND ((:tenant_id IS NULL AND decision.tenant_id IS NULL) OR decision.tenant_id = :tenant_id)
ORDER BY {human_decision_sql("decision")} DESC
ON CONFLICT (pair_key) DO NOTHING
"""

_UPDATE_CANDIDATE_LINKS_SQL = f"""
UPDATE entity_resolution_candidates candidate
SET decision_id = links.decision_id,
    updated_at = :timestamp
FROM tmp_entity_resolution_decision_links links
WHERE candidate.run_id = :run_id
  AND {
    same_scope_sql(
        "candidate.project_branch_id",
        ":project_branch_id",
        left_table="entity_resolution_candidates",
    )
}
  AND candidate.project_id = :project_id
  AND candidate.entity_type_name = :entity_type_name
  AND candidate.pair_key = links.pair_key
  AND ((:tenant_id IS NULL AND candidate.tenant_id IS NULL) OR candidate.tenant_id = :tenant_id)
  AND candidate.action IN (:auto_action, :cannot_link_action, :review_action)
"""

_SELECT_RETIRED_PAIR_KEYS_SQL = f"""
SELECT DISTINCT c.pair_key
FROM tmp_entity_resolution_candidate_inputs c
WHERE c.run_id = :run_id
  AND c.project_id = :project_id
  AND c.entity_type_name = :entity_type_name
  AND ((:tenant_id IS NULL AND c.tenant_id IS NULL) OR c.tenant_id = :tenant_id)
  AND c.action IN (:auto_action, :cannot_link_action, :review_action)
  AND (
    NOT EXISTS (
        SELECT 1
        FROM entities source_entity
        WHERE source_entity.id = c.source_entity_id
          AND source_entity.project_id = c.project_id
          AND ((:tenant_id IS NULL AND source_entity.tenant_id IS NULL)
               OR source_entity.tenant_id = :tenant_id)
          AND (
               {main_owned_sql("source_entity", table="entities")}
               OR {branch_owned_sql("source_entity", table="entities")}
          )
    )
    OR NOT EXISTS (
        SELECT 1
        FROM entities candidate_entity
        WHERE candidate_entity.id = c.candidate_entity_id
          AND candidate_entity.project_id = c.project_id
          AND ((:tenant_id IS NULL AND candidate_entity.tenant_id IS NULL)
               OR candidate_entity.tenant_id = :tenant_id)
          AND (
               {main_owned_sql("candidate_entity", table="entities")}
               OR {branch_owned_sql("candidate_entity", table="entities")}
          )
    )
  )
"""

_SELECT_DECISION_LINKS_SQL = """
SELECT pair_key, decision_id
FROM tmp_entity_resolution_decision_links
"""
_SELECT_DECISION_LINK_COUNT_SQL = """
SELECT count(*)::bigint AS link_count
FROM tmp_entity_resolution_decision_links
"""

_LINK_EXISTING_TERMINAL_DECISIONS_STATEMENT = text(_LINK_EXISTING_TERMINAL_DECISIONS_SQL)
