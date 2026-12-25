"""Lookup of cross-project candidate pairs that do not need re-adjudication."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope_sql import (
    branch_overlay_predicate_sql,
    branch_scope_sql_params,
    exact_branch_predicate_sql,
)
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.models.knowledge.identity_resolution_constants import (
    CROSS_PROJECT_LINK_SOURCE_KIND,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_RUN_COMPLETED,
)
from backend.modules.ontology.cross_project_resolution.links import (
    LINK_TYPE_KEY,
    TARGET_PROJECT_KEY,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_PROBABILISTIC_FS,
)
from backend.modules.ontology.identity_resolution.decisions.stale_fs_rejections import (
    run_can_rejudge_fs_rejections,
)
from backend.modules.ontology.identity_resolution.decisions.terminal_decisions import (
    _policy_equivalent_contract_ids,
)
from backend.modules.ontology.resolution.decision_proposals import resolution_pair_key

Pair = tuple[uuid.UUID, uuid.UUID]


def _decided_sql(*, include_unchanged_cannot_link: bool) -> Any:
    decisions = "entity_resolution_decisions"
    own_decision = exact_branch_predicate_sql("d", table=decisions)
    visible_decision = branch_overlay_predicate_sql("d", table=decisions)
    visible_link = branch_overlay_predicate_sql(
        "r", table="entity_relationships", resource_kind="relationship"
    )
    branches = [
        f"""
        SELECT d.source_entity_id, d.candidate_entity_id
        FROM entity_resolution_decisions d
        WHERE d.project_id = :project_id
          AND d.tenant_id IS NOT DISTINCT FROM :tenant_id
          AND {visible_decision}
          AND d.pair_key = ANY(CAST(:pair_keys AS text[]))
          AND (
            (d.status = 'proposed' AND {own_decision})
            OR (d.status = 'rejected' AND d.protected)
          )
        """,
        f"""
        SELECT r.from_entity_id, r.to_entity_id
        FROM entity_relationships r
        WHERE r.project_id = :project_id
          AND r.relationship_type = :link_name
          AND {visible_link}
          AND r.from_entity_id = ANY(CAST(:sources AS uuid[]))
        """,
    ]
    if include_unchanged_cannot_link:
        visible_candidate = branch_overlay_predicate_sql(
            "c", table="entity_resolution_candidates"
        )
        visible_run = branch_overlay_predicate_sql("cr", table="entity_resolution_runs")
        visible_source = branch_overlay_predicate_sql(
            "src", table="entities", resource_kind="entity"
        )
        target_main = main_owned_sql("tgt", table="entities")
        branches.append(
            f"""
            SELECT c.source_entity_id, c.candidate_entity_id
            FROM entity_resolution_candidates c
            JOIN entity_resolution_runs cr ON cr.id = c.run_id
            JOIN entities src
              ON src.id = c.source_entity_id
             AND src.project_id = :project_id
            JOIN entities tgt
              ON tgt.id = c.candidate_entity_id
             AND tgt.project_id = :target_project_id
            WHERE c.project_id = :project_id
              AND c.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND c.source_kind = :source_kind
              AND c.action = :cannot_link_action
              AND c.pair_key = ANY(CAST(:pair_keys AS text[]))
              AND c.evidence ->> :link_type_key = :link_name
              AND c.evidence ->> :target_project_key = :target_project_id_text
              AND cr.status = :completed_status
              AND cr.contract_id = ANY(CAST(:policy_contract_ids AS uuid[]))
              AND {visible_candidate}
              AND {visible_run}
              AND {visible_source}
              AND {target_main}
              AND src.updated_at <= c.created_at
              AND tgt.updated_at <= c.created_at
              AND NOT (
                :rejudge_stale_fs
                AND c.evidence ->> 'backend' = :probabilistic_fs_backend
              )
            """
        )
    return text("\nUNION\n".join(branches))


def decided_pairs(
    session: Session,
    *,
    run: EntityResolutionRun,
    target_project_id: uuid.UUID,
    link_name: str,
    pairs: set[Pair],
) -> set[Pair]:
    """Pairs that already have a link, decision, open review, or unchanged cannot-link verdict.

    An open proposal stays in the review queue as it is rather than being judged
    again; a superseded or unprotected closed decision is judged again. A prior
    completed run's ``cannot_link`` candidate under a policy-equivalent contract
    is reused only while neither endpoint record has been modified since that
    candidate was recorded.
    """

    if not pairs:
        return set()
    policy_contract_ids = _policy_equivalent_contract_ids(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        entity_type_name=run.entity_type_name,
        contract_id=run.contract_id,
    )
    include_cannot_link = bool(policy_contract_ids)
    params: dict[str, Any] = {
        **branch_scope_sql_params(),
        "project_id": run.project_id,
        "tenant_id": run.tenant_id,
        "link_name": link_name,
        "pair_keys": [resolution_pair_key(*pair) for pair in pairs],
        "sources": sorted({str(source) for source, _target in pairs}),
    }
    if include_cannot_link:
        params.update(
            {
                "target_project_id": target_project_id,
                "target_project_id_text": str(target_project_id),
                "source_kind": CROSS_PROJECT_LINK_SOURCE_KIND,
                "cannot_link_action": RESOLUTION_CANDIDATE_CANNOT_LINK,
                "link_type_key": LINK_TYPE_KEY,
                "target_project_key": TARGET_PROJECT_KEY,
                "completed_status": RESOLUTION_RUN_COMPLETED,
                "policy_contract_ids": policy_contract_ids,
                "rejudge_stale_fs": run_can_rejudge_fs_rejections(run),
                "probabilistic_fs_backend": RESOLUTION_ENGINE_PROBABILISTIC_FS,
            }
        )
    rows = session.execute(
        _decided_sql(include_unchanged_cannot_link=include_cannot_link),
        params,
    ).all()
    return {(row[0], row[1]) for row in rows} & pairs


__all__ = ["decided_pairs"]
