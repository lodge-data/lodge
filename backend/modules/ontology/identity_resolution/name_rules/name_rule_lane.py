"""Deterministic candidate lane for the contract's approved name rules.

Runs before the probabilistic lane and claims its pairs in ``pair_actions``,
which is the mechanism: the scoring path only scores keys not already claimed.
Emitting the merge and then scoring it would save nothing.

Links are a SPANNING STAR, not the full pair set. Merging is transitive, so
attaching N records to one keeper takes N-1 edges; the group's N*(N-1)/2
comparisons are what the rule exists to avoid.

Rules come off the run's own contract, so a run's deterministic merges stay
reproducible from the contract version it pinned.
"""

from __future__ import annotations

import uuid
from collections import Counter
from itertools import combinations
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_NAME_RULE_SAME_ENTITY,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_builders import (
    _new_candidate,
    _pair_already_claimed,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_retention import (
    candidate_persistence_label,
    should_persist_decision_candidate,
)
from backend.modules.ontology.identity_resolution.common import (
    _choose_keeper,
    _entities_by_id,
    persist_candidates_tolerating_retirement,
)
from backend.modules.ontology.identity_resolution.name_rules.name_rule_sql import (
    normalized_name_sql,
)
from backend.modules.ontology.identity_resolution.name_rules.name_rule_store import (
    rule_names,
    stored_name_rules,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    candidate_type_scope,
    type_scope_predicate,
)
from backend.modules.ontology.identity_resolution.types import (
    CandidateBuildResult,
    pair_key,
)


def _tenant_predicate_sql(alias: str) -> str:
    # Same predicate the blocking lane uses. `(:tenant_id IS NULL OR ...)` is
    # NOT equivalent: under a NULL tenant it drops the filter entirely and
    # matches every tenant's rows in the project.
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


def _name_rule_candidates_from_db(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    pair_actions: dict[str, str],
    persist_candidates: bool = True,
) -> CandidateBuildResult:
    """Emit deterministic merges for every approved ``same_entity`` name rule."""

    # Keyed by the rule's primary name; `covers` maps every name the rule spans
    # back to it, so an alias rule pulls all its spellings into ONE group. A
    # per-name grouping would leave `CIA` and `Central Intelligence Agency` as
    # two entities no matter how confidently the rule says they are one.
    ruled = {
        entry["normalized_name"]: entry
        for entry in stored_name_rules(contract)
        if entry.get("decision") == RESOLUTION_NAME_RULE_SAME_ENTITY
    }
    covers = {name: key for key, entry in ruled.items() for name in rule_names(entry)}
    if not ruled:
        return CandidateBuildResult(candidates=[], stats={"skipped": "no_name_rules"})

    # Subtype family AND branch overlay, exactly as the blocking lane scopes the
    # name blocks this lane pre-empts. A bare `entity_type = :name` would also
    # match nothing for a wildcard contract.
    scope = candidate_type_scope(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        entity_type=contract.entity_type_name,
    )
    if scope.is_empty:
        return CandidateBuildResult(candidates=[], stats={"skipped": "empty_type_scope"})

    rows = session.execute(
        text(
            f"""
            SELECT
                {normalized_name_sql("e.canonical_name")} AS normalized_name,
                e.id AS entity_id
            FROM entities e
            WHERE e.project_id = :project_id
              AND {_tenant_predicate_sql("e")}
              AND {type_scope_predicate("e")}
              AND e.archived_at IS NULL
              AND {normalized_name_sql("e.canonical_name")} = ANY(
                    CAST(:ruled_names AS text[])
              )
            """
        ),
        {
            "project_id": str(run.project_id),
            "tenant_id": str(run.tenant_id) if run.tenant_id else None,
            "ruled_names": list(covers),
            **scope.sql_params(),
        },
    ).all()
    if not rows:
        return CandidateBuildResult(candidates=[], stats={"skipped": "no_matching_entities"})

    groups: dict[str, list[uuid.UUID]] = {}
    for row in rows:
        key = covers.get(str(row.normalized_name))
        if key is None:
            continue
        groups.setdefault(key, []).append(uuid.UUID(str(row.entity_id)))

    # Loaded once for survivorship: the keeper is chosen by record quality, the
    # same way every other deterministic lane chooses it, so a 40-mention record
    # is never retired into a 1-mention stub.
    entity_lookup = _entities_by_id(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        entity_type_name=contract.entity_type_name,
        entity_ids={entity_id for ids in groups.values() for entity_id in ids},
        comparable_types=frozenset(scope.comparable) or None,
    )

    candidates: list[EntityResolutionCandidate] = []
    persisted: list[EntityResolutionCandidate] = []
    action_counts: Counter[str] = Counter()
    by_rule: dict[str, Any] = {}
    deferred: list[str] = []

    for normalized_name, entity_ids in groups.items():
        distinct = sorted({eid for eid in entity_ids if eid in entity_lookup}, key=str)
        if len(distinct) < 2:
            continue
        keeper = _choose_keeper(entity_lookup, distinct, contract=contract)
        rest = [entity_id for entity_id in distinct if entity_id != keeper]

        # A star cannot honour a pairwise constraint: dropping one blocked edge
        # still unites that record with the rest through the keeper. If any pair
        # in the group is already claimed against merging, the whole group falls
        # through to the adjudicator rather than being partially merged.
        blocked = [
            (left, right)
            for left, right in combinations(distinct, 2)
            if _pair_already_claimed(
                pair_actions, pair_key(left, right), RESOLUTION_CANDIDATE_AUTO_MERGE
            )
        ]
        if blocked:
            deferred.append(normalized_name)
            by_rule[normalized_name] = {
                "group_size": len(distinct),
                "links_emitted": 0,
                "deferred_to_adjudicator": True,
                "blocked_pairs": len(blocked),
            }
            continue

        rule = ruled[normalized_name]
        display = rule.get("display_name") or normalized_name
        aliases = [alias for alias in (rule.get("aliases") or [])]
        explanation = (
            f"Approved name rule: {display!r} and {len(aliases)} alias(es) name "
            f"the same {contract.entity_type_name}."
            if aliases
            else (
                f"Approved name rule: every {contract.entity_type_name} named "
                f"{display!r} is the same entity."
            )
        )
        # Claim EVERY pair in the group, not just the keeper's spokes. The
        # merge links are a star, but the claim has to be the whole clique:
        # a member-to-member pair left unclaimed is one the probabilistic lane
        # is free to block, score and rule on. On the archive corpus that is not
        # theoretical -- 101 entities named KUBARK claimed 100 keeper pairs
        # and left 4,950 for the adjudicator, which scored six of them and
        # called two byte-identical KUBARK records `distinct` at 0.6
        # confidence. Every pair inside a group being merged into one entity
        # is auto_merge by construction, so saying so costs nothing and
        # keeps the scorer out of a question an operator already settled.
        for left, right in combinations(distinct, 2):
            pair_actions.setdefault(pair_key(left, right), RESOLUTION_CANDIDATE_AUTO_MERGE)

        for duplicate_id in rest:
            key = pair_key(keeper, duplicate_id)
            pair_actions[key] = RESOLUTION_CANDIDATE_AUTO_MERGE
            action_counts[RESOLUTION_CANDIDATE_AUTO_MERGE] += 1
            candidate = _new_candidate(
                run=run,
                contract=contract,
                pair=key,
                source_entity_id=keeper,
                candidate_entity_id=duplicate_id,
                source_kind="name_rule",
                score=1.0,
                action=RESOLUTION_CANDIDATE_AUTO_MERGE,
                explanation=explanation,
                evidence={
                    "name_rule": {
                        "normalized_name": normalized_name,
                        "display_name": display,
                        "group_size": len(distinct),
                        "aliases": aliases,
                        "approved_via": rule.get("approved_via"),
                        "approved_by": rule.get("approved_by"),
                        "note": rule.get("note"),
                        "contract_version": contract.version,
                    }
                },
            )
            # Built unconditionally, stored conditionally -- the preflight runs
            # with persist_candidates=False and its activation gates must still
            # see the merges this lane would make.
            candidates.append(candidate)
            if persist_candidates and should_persist_decision_candidate(
                contract, RESOLUTION_CANDIDATE_AUTO_MERGE
            ):
                persisted.append(candidate)
        by_rule[normalized_name] = {
            "group_size": len(distinct),
            "links_emitted": len(rest),
            "pairwise_avoided": len(distinct) * (len(distinct) - 1) // 2,
        }

    persisted, _dropped_retired = persist_candidates_tolerating_retirement(
        session, candidates=persisted, run_id=run.id
    )

    return CandidateBuildResult(
        candidates=candidates,
        stats={
            "source": "approved_name_rules",
            "rules_applied": len(by_rule) - len(deferred),
            "candidate_pairs": sum(action_counts.values()),
            "auto_merge": action_counts.get(RESOLUTION_CANDIDATE_AUTO_MERGE, 0),
            "cannot_link": 0,
            "deferred_groups": deferred,
            "pairwise_avoided": sum(entry.get("pairwise_avoided", 0) for entry in by_rule.values()),
            "stored_candidates": len(persisted),
            "candidate_persistence": candidate_persistence_label(
                persist_candidates=persist_candidates,
                stored_count=len(persisted),
                generated_count=len(candidates),
            ),
            "by_rule": by_rule,
        },
    )
