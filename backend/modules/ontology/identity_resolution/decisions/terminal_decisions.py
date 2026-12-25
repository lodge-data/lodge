"""Protected decision lookups for identity-resolution candidate generation."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from itertools import islice

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.models.knowledge.entity_resolution_decisions import RESOLUTION_DECISION_REJECTED
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_CANDIDATE_SPECIALIZATION,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.decisions.branch_visibility import (
    cycle_owned_branch_sql,
    settled_decision_branch_sql,
)
from backend.modules.ontology.identity_resolution.decisions.stale_fs_rejections import (
    STALE_FS_REJECTION_SQL,
    run_can_rejudge_fs_rejections,
    stale_fs_rejection_params,
)
from backend.modules.ontology.specialization import SPECIALIZATION_RELATIONSHIP_TYPE

_EXISTING_DECISION_LOOKUP_BATCH_SIZE = 20_000


def _policy_equivalent_contract_ids(*args: object, **kwargs: object) -> list[str]:
    """Imported inside the call, not at module scope.

    This module is pulled in by the candidate lane, which the identity-resolution
    package ``__init__`` imports on the way up. A module-level import of the
    contract-policy module therefore closes a cycle -- that module reaches the
    package to read the contract columns, and the package reaches back here --
    and which side raises depends only on who imports first. Deferring to call
    time makes the order irrelevant.
    """

    from backend.modules.ontology.identity_resolution.contract_policy_identity import (
        policy_equivalent_contract_ids,
    )

    return policy_equivalent_contract_ids(*args, **kwargs)  # type: ignore[arg-type]


# Terminal decisions are read with Main OVERLAID, not with an exact branch
# match. A branch is a checkout of Main, so a pair Main has already settled is
# settled here too, and the run that asks "have I decided this pair?" has to
# see the same history the run that reads the entities does -- those entity
# reads have always been overlay (branch_resource_overlay_predicate_sql), so an
# exact match on decisions made a branch read the whole corpus against none of
# its own memory.
#
# Two consequences, both wanted. Cost: a branch stops re-adjudicating pairs
# Main already scored, which on the archive corpus was the entire pass-1 frontier
# every time a branch was created. Correctness, and the more serious of the
# two: an operator's PROTECTED cannot-link on Main is a promise about the pair,
# and under an exact match a branch silently did not inherit it and could merge
# a pair a human had forbidden.
#
# Overlay is safe against a branch that has its own row for the same pair. The
# unique index is (tenant, project, branch, type, pair_key), so Main's row and
# the branch's row coexist; every consumer here reduces to a set of pair keys
# or to a constant action per key, so seeing both is idempotent. It is NOT safe
# to widen this to sibling branches: only Main (the unlabelled rows) is an
# ancestor.

AUTOMATED_DECISION_TERMINAL_SCOPE_SQL = """
(
  source_run.id IS NULL
  OR source_run.status = 'completed'
  OR (
    :evaluation_graph_revision_id <> ''
    AND source_run.metadata_json ->> 'evaluation_graph_revision_id'
        = :evaluation_graph_revision_id
  )
  OR (
    decision.resolution_run_id IS DISTINCT FROM :run_id
    AND (
      :cycle_run_id = ''
      OR (
        source_run.id::text IS DISTINCT FROM :cycle_run_id
        AND source_run.metadata_json #>> '{resolution_cycle,cycle_run_id}'
            IS DISTINCT FROM :cycle_run_id
      )
    )
  )
)
"""


def _terminal_cannot_link_pair_actions_sql() -> str:
    """Built per call, never at import.

    The branch predicates below read the ambient scope when the string is
    BUILT. As a module-level f-string this froze at import time -- when no
    branch is pinned -- so every one of these lookups was permanently
    restricted to Main-owned rows, whatever scope the caller was in. That
    silently discarded a protected cannot-link recorded inside a
    branch: the branch could merge a pair a human had forbidden there.
    """

    return f"""
SELECT
    decision.pair_key,
    :cannot_link_action AS action
FROM entity_resolution_decisions decision
LEFT JOIN entity_resolution_runs source_run
  ON source_run.id = decision.resolution_run_id
WHERE decision.project_id = :project_id
  -- Cross-keyspace: a wildcard run must honor terminal decisions stamped
  -- under CONCRETE types (pre-cutover manual rows), and a concrete run must
  -- honor '*'-stamped ones - a human's protected cannot-link is a promise
  -- about the PAIR, whatever keyspace recorded it.
  AND (
    :entity_type_name = '*'
    OR decision.entity_type_name = :entity_type_name
    OR decision.entity_type_name = '*'
  )
  AND ((:tenant_id IS NULL AND decision.tenant_id IS NULL)
       OR decision.tenant_id = :tenant_id)
  AND {settled_decision_branch_sql("decision")}
  AND (
    source_run.id IS NULL
    OR {settled_decision_branch_sql("source_run")}
  )
  AND decision.status = :rejected_status
  AND (
    -- An operator's protected rejection is a durable promise across contracts.
    (decision.protected IS TRUE
     AND decision.resolution_disposition IS DISTINCT FROM 'auto_applied')
    -- Automated rejections are terminal only under the policy that produced
    -- them: a new contract version must be able to reconsider the pair. That is
    -- a question about POLICY, not about which contract row holds it, so the
    -- match is over every fingerprint-equal contract rather than one id. See
    -- contract_policy_identity.
    OR (
      :include_automated IS TRUE
      AND
      decision.resolution_disposition = 'auto_applied'
      AND source_run.contract_id = ANY(CAST(:policy_contract_ids AS uuid[]))
      AND NOT (:rejudge_stale_fs AND {STALE_FS_REJECTION_SQL})
      -- Interrupted work is reusable when the immutable evaluation graph is
      -- unchanged. Without a graph revision, unfinished same-cycle work still
      -- fails closed so a changed candidate universe cannot inherit it.
      AND {AUTOMATED_DECISION_TERMINAL_SCOPE_SQL}
    )
  )
"""


def _reusable_open_review_pair_actions_sql() -> str:
    """Built per call: see _terminal_cannot_link_pair_actions_sql."""

    return f"""
SELECT decision.pair_key, :review_action AS action
FROM entity_resolution_decisions decision
JOIN entity_resolution_runs source_run
  ON source_run.id = decision.resolution_run_id
WHERE decision.project_id = :project_id
  AND decision.tenant_id IS NOT DISTINCT FROM :tenant_id
  -- Deliberately EXACT while the terminal lookups above are overlay. This
  -- reuses still-open proposals from the same cycle, and a cycle belongs to
  -- one branch: inheriting Main's open reviews would adopt proposals nobody
  -- made in this checkout.
  AND {cycle_owned_branch_sql("decision")}
  AND {cycle_owned_branch_sql("source_run")}
  AND (
    :entity_type_name = '*'
    OR decision.entity_type_name = :entity_type_name
    OR decision.entity_type_name = '*'
  )
  AND decision.status = 'proposed'
  AND source_run.contract_id = :contract_id
  AND source_run.metadata_json #>> '{{resolution_cycle,cycle_run_id}}' = :cycle_run_id
  AND source_run.metadata_json ->> 'evaluation_graph_revision_id'
      IS NOT DISTINCT FROM :evaluation_graph_revision_id
"""


def _existing_specialization_pair_actions_sql() -> str:
    """Built per call: see _terminal_cannot_link_pair_actions_sql."""

    return f"""
SELECT
    CASE
      WHEN relationship.from_entity_id::text < relationship.to_entity_id::text
      THEN relationship.from_entity_id::text || ':' || relationship.to_entity_id::text
      ELSE relationship.to_entity_id::text || ':' || relationship.from_entity_id::text
    END AS pair_key,
    :specialization_action AS action
FROM entity_relationships relationship
WHERE relationship.project_id = :project_id
  AND relationship.tenant_id IS NOT DISTINCT FROM :tenant_id
  AND relationship.relationship_type = :specialization_type
  -- Suppressed specializations are historical terminal facts too. They commonly
  -- arise when a later identity merge would collapse the edge into a self-loop;
  -- rescoring and re-applying the pair would undo that suppression.
  AND relationship.review_status IN ('accepted', 'suppressed')
  -- Relationships ARE a registered asset kind, so the overlay has to hide the
  -- Main rows this branch replaced; a plain overlay would resurrect a
  -- specialization the branch already edited.
  AND {branch_resource_overlay_predicate_sql("relationship", resource_kind="relationship")}
"""


def automated_decision_terminal_scope_params(
    run: EntityResolutionRun | None,
) -> dict[str, object]:
    run_metadata = dict(getattr(run, "metadata_json", {}) or {})
    return {
        "rejudge_stale_fs": run_can_rejudge_fs_rejections(run),
        **stale_fs_rejection_params(),
        "run_id": getattr(run, "id", None),
        "cycle_run_id": str(
            dict(run_metadata.get("resolution_cycle") or {}).get("cycle_run_id") or ""
        ),
        "evaluation_graph_revision_id": str(run_metadata.get("evaluation_graph_revision_id") or ""),
    }


def protected_cannot_link_pair_actions(
    session: Session,
    *,
    run: EntityResolutionRun,
    include_automated: bool = True,
) -> dict[str, str]:
    rows = session.execute(
        text(_terminal_cannot_link_pair_actions_sql()),
        {
            "tenant_id": run.tenant_id,
            "project_id": run.project_id,
            "entity_type_name": run.entity_type_name,
            # Skipped outright when automated decisions are not being consulted:
            # the SQL guards that whole clause behind :include_automated, and
            # the only production caller passes False. Resolving it anyway
            # meant a contract read and a hash of every version's JSONB on every
            # candidate build, for a value the query would not look at.
            "policy_contract_ids": (
                _policy_equivalent_contract_ids(
                    session,
                    tenant_id=run.tenant_id,
                    project_id=run.project_id,
                    entity_type_name=run.entity_type_name,
                    contract_id=run.contract_id,
                )
                if include_automated
                else []
            ),
            "include_automated": include_automated,
            **automated_decision_terminal_scope_params(run),
            "rejected_status": RESOLUTION_DECISION_REJECTED,
            "cannot_link_action": RESOLUTION_CANDIDATE_CANNOT_LINK,
            **branch_scope_sql_params(),
        },
    ).all()
    return {str(row.pair_key): str(row.action) for row in rows}


def terminal_decision_pair_keys(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    contract_id: uuid.UUID | None,
    run: EntityResolutionRun | None,
    pair_keys: set[str],
    batch_size: int = _EXISTING_DECISION_LOOKUP_BATCH_SIZE,
) -> set[str]:
    """Return terminal decisions for one bounded candidate batch."""

    if not pair_keys:
        return set()
    statement = text(
        f"""
            SELECT decision.pair_key
            FROM entity_resolution_decisions decision
            LEFT JOIN entity_resolution_runs source_run
              ON source_run.id = decision.resolution_run_id
            WHERE decision.project_id = :project_id
              AND decision.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND {settled_decision_branch_sql("decision")}
              AND (
                source_run.id IS NULL
                OR {settled_decision_branch_sql("source_run")}
              )
              AND (
                :entity_type_name = '*'
                OR decision.entity_type_name = :entity_type_name
                OR decision.entity_type_name = '*'
              )
              AND (
                (
                  decision.status = 'accepted'
                  AND decision.resolution_disposition IS DISTINCT FROM 'auto_applied'
                )
                OR (
                  decision.status = 'rejected'
                  AND decision.protected IS TRUE
                  AND decision.resolution_disposition IS DISTINCT FROM 'auto_applied'
                )
                OR (
                  decision.resolution_disposition = 'auto_applied'
                  AND (
                    decision.status = 'accepted'
                    OR (
                      decision.status = 'rejected'
                      AND source_run.contract_id
                          = ANY(CAST(:policy_contract_ids AS uuid[]))
                      AND NOT (:rejudge_stale_fs AND {STALE_FS_REJECTION_SQL})
                    )
                  )
                  AND {AUTOMATED_DECISION_TERMINAL_SCOPE_SQL}
                )
              )
              AND decision.pair_key = ANY(CAST(:pair_keys AS text[]))
            """
    )
    # Resolved once, outside the loop: the contracts cannot change mid-run, and
    # a 100k-pair candidate batch fans out into five of these lookups.
    policy_contract_ids = _policy_equivalent_contract_ids(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
        contract_id=contract_id,
    )
    existing: set[str] = set()
    for pair_key_batch in _pair_key_batches(
        pair_keys,
        batch_size=batch_size,
    ):
        rows = session.execute(
            statement,
            {
                "tenant_id": tenant_id,
                "project_id": project_id,
                "entity_type_name": entity_type_name,
                "policy_contract_ids": policy_contract_ids,
                **automated_decision_terminal_scope_params(run),
                "pair_keys": pair_key_batch,
                **branch_scope_sql_params(),
            },
        )
        existing.update(str(row.pair_key) for row in rows)
    return existing


def _pair_key_batches(pair_keys: set[str], *, batch_size: int) -> Iterator[list[str]]:
    iterator = iter(pair_keys)
    while batch := list(islice(iterator, batch_size)):
        yield batch


def reusable_open_review_pair_actions(
    session: Session,
    *,
    run: EntityResolutionRun,
) -> dict[str, str]:
    """Open reviews safely reusable within the same unchanged graph cycle."""

    metadata = dict(run.metadata_json or {})
    cycle_run_id = str(dict(metadata.get("resolution_cycle") or {}).get("cycle_run_id") or "")
    if not cycle_run_id or "evaluation_graph_revision_id" not in metadata:
        return {}
    rows = session.execute(
        text(_reusable_open_review_pair_actions_sql()),
        {
            "tenant_id": run.tenant_id,
            "project_id": run.project_id,
            "entity_type_name": run.entity_type_name,
            "contract_id": run.contract_id,
            "cycle_run_id": cycle_run_id,
            "evaluation_graph_revision_id": metadata.get("evaluation_graph_revision_id"),
            "review_action": RESOLUTION_CANDIDATE_REVIEW,
            **branch_scope_sql_params(),
        },
    ).all()
    return {str(row.pair_key): str(row.action) for row in rows}


def existing_specialization_pair_actions(
    session: Session,
    *,
    run: EntityResolutionRun,
) -> dict[str, str]:
    """Accepted or suppressed specialization facts are terminal until repaired."""

    rows = session.execute(
        text(_existing_specialization_pair_actions_sql()),
        {
            "tenant_id": run.tenant_id,
            "project_id": run.project_id,
            "specialization_type": SPECIALIZATION_RELATIONSHIP_TYPE,
            "specialization_action": RESOLUTION_CANDIDATE_SPECIALIZATION,
            **branch_scope_sql_params(),
        },
    ).all()
    return {str(row.pair_key): str(row.action) for row in rows}


__all__ = [
    "AUTOMATED_DECISION_TERMINAL_SCOPE_SQL",
    "automated_decision_terminal_scope_params",
    "existing_specialization_pair_actions",
    "protected_cannot_link_pair_actions",
    "reusable_open_review_pair_actions",
    "terminal_decision_pair_keys",
]
