"""Candidate-row construction + human-readable outcome explanations.

Split out of ``candidates.py``. Self-contained: consumed by
``_score_and_classify_pairs`` (still in ``candidates.py``) and by the
hard-identifier / composite-key candidate lanes.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_SPECIALIZATION,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_HUMAN_REVIEW,
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    RESOLUTION_ENGINE_LLM_JUDGE,
    RESOLUTION_ENGINE_PROBABILISTIC_FS,
)
from backend.modules.ontology.identity_resolution.outcomes import DISTINCT, SAME_ENTITY


def _new_candidate(
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    pair: str,
    source_entity_id: uuid.UUID,
    candidate_entity_id: uuid.UUID,
    source_kind: str,
    score: float,
    action: str,
    explanation: str,
    evidence: dict[str, Any],
) -> EntityResolutionCandidate:
    return EntityResolutionCandidate(
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        run_id=run.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        pair_key=pair,
        source_entity_id=source_entity_id,
        candidate_entity_id=candidate_entity_id,
        source_kind=source_kind,
        score=score,
        action=action,
        explanation=explanation,
        evidence=evidence,
    )


def _pair_already_claimed(pair_actions: dict[str, str], key: str, next_action: str) -> bool:
    previous = pair_actions.get(key)
    if previous is None:
        return False
    if previous == RESOLUTION_CANDIDATE_CANNOT_LINK:
        return True
    return next_action != RESOLUTION_CANDIDATE_CANNOT_LINK


# What each scoring backend is called in a candidate's explanation.
_ADJUDICATOR_NAMES = {
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER: "M3 reranker",
    RESOLUTION_ENGINE_LLM_JUDGE: "LLM judge",
    RESOLUTION_ENGINE_PROBABILISTIC_FS: "The binary FS scorer",
}


def _outcome_explanation(outcome: str, scoring_backend: str, *, action: str) -> str:
    """A human explanation of how a categorical outcome became a candidate action."""

    if scoring_backend == RESOLUTION_ENGINE_HUMAN_REVIEW:
        # Nothing scored the pair: the contract has no adjudicator or sends every
        # pair to a person. Naming a judge here would claim a verdict nobody gave.
        return "No adjudicator scored this pair; held for human review."
    adjudicator = _ADJUDICATOR_NAMES.get(scoring_backend, "The adjudicator")
    if action == RESOLUTION_CANDIDATE_AUTO_MERGE:
        return f"{adjudicator} ruled the pair the same entity; auto-merged."
    if action == RESOLUTION_CANDIDATE_SPECIALIZATION:
        return (
            f"{adjudicator} ruled the pair a specialization ({outcome}); "
            "recorded a specialization_of relationship."
        )
    if action == RESOLUTION_CANDIDATE_CANNOT_LINK:
        return f"{adjudicator} ruled the pair distinct; recorded a protected non-match."
    # Review band.
    if outcome == SAME_ENTITY:
        return (
            f"{adjudicator} ruled the pair the same entity, but a structural guard "
            "held it for human review."
        )
    if outcome == DISTINCT:
        # Deliberately does NOT name a cause. This string is chosen from action
        # and outcome alone, so the previous wording -- "because cannot-link
        # automation is disabled" -- asserted a reason it had never checked, and
        # sent a debugging session chasing a flag that was switched off.
        return (
            f"{adjudicator} ruled the pair distinct, below the confidence "
            "required to record it automatically; held for human review."
        )
    return f"{adjudicator} had insufficient context; held for human review."
