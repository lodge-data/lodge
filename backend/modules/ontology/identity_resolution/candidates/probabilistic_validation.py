"""Structural auto-merge validators for a same_entity verdict.

These guards never decide identity -- the adjudicator (M3 or the LLM judge) does
that, categorically. They only gate whether a ``same_entity`` verdict is safe to
auto-apply or must be held for human review: a same-named cluster sharing an
ambiguous weak identifier, a person/author merge the policy withholds, etc.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    EntityResolutionContract,
)
from backend.modules.ontology.identity_resolution.person_types import (
    is_person_like_entity_type,
)
from backend.modules.ontology.identity_resolution.types import _name_block


@dataclass(frozen=True)
class AutoMergeValidation:
    allowed: bool
    blocked_reasons: list[str]


def only_soft_auto_merge_blocks(blocked_reasons: list[str]) -> bool:
    """Consensus may override evidence ambiguity, never ontology boundaries."""

    return bool(blocked_reasons) and set(blocked_reasons) <= {
        "missing_shared_weak_identifier",
        "ambiguous_weak_identifier_name_block",
    }


def probabilistic_pair_auto_merge_validation(
    contract: EntityResolutionContract,
    *,
    left_entity_type: str,
    right_entity_type: str,
    same_rigid_family: bool,
    shared_weak_claims: set[tuple[str, str]],
    weak_claim_name_blocks: dict[tuple[str, str], set[str]],
) -> AutoMergeValidation:
    blocked_reasons: list[str] = []
    if contract.strategy != RESOLUTION_STRATEGY_PROBABILISTIC_AUTO:
        blocked_reasons.append("strategy_not_probabilistic_auto")
    policy = dict(contract.cluster_validation_policy or {})
    if not same_rigid_family:
        blocked_reasons.append("different_rigid_family")
    if (
        is_person_like_entity_type(left_entity_type)
        or is_person_like_entity_type(right_entity_type)
    ) and not bool(policy.get("person_probabilistic_auto_merge", False)):
        blocked_reasons.append("person_probabilistic_auto_merge_disabled")
    weak_namespaces = set(contract.weak_identifier_namespaces or [])
    if (
        weak_namespaces
        and not shared_weak_claims
        and not bool(policy.get("allow_name_only_probabilistic_auto_merge", False))
    ):
        blocked_reasons.append("missing_shared_weak_identifier")
    ambiguous_shared_claims = [
        claim for claim in shared_weak_claims if len(weak_claim_name_blocks.get(claim, set())) > 1
    ]
    if ambiguous_shared_claims and not bool(
        policy.get("allow_ambiguous_weak_identifier_auto_merge", False)
    ):
        blocked_reasons.append("ambiguous_weak_identifier_name_block")
    return AutoMergeValidation(
        allowed=not blocked_reasons,
        blocked_reasons=blocked_reasons,
    )


def shared_claims(
    left_id: uuid.UUID,
    right_id: uuid.UUID,
    *,
    namespaces: set[str],
    claims_by_entity: dict[uuid.UUID, list[Any]],
) -> set[tuple[str, str]]:
    if not namespaces:
        return set()
    left_claims = {
        (claim.namespace_name, claim.normalized_value)
        for claim in claims_by_entity.get(left_id, [])
        if claim.namespace_name in namespaces
    }
    right_claims = {
        (claim.namespace_name, claim.normalized_value)
        for claim in claims_by_entity.get(right_id, [])
        if claim.namespace_name in namespaces
    }
    return left_claims & right_claims


def weak_claim_name_blocks(
    *,
    entity_lookup: dict[uuid.UUID, Any],
    claims_by_entity: dict[uuid.UUID, list[Any]],
    weak_namespaces: set[str],
) -> dict[tuple[str, str], set[str]]:
    if not weak_namespaces:
        return {}
    name_blocks: dict[tuple[str, str], set[str]] = defaultdict(set)
    for entity_id, entity in entity_lookup.items():
        normalized_name = _name_block(entity.canonical_name)
        if not normalized_name:
            continue
        for claim in claims_by_entity.get(entity_id, []):
            if claim.namespace_name in weak_namespaces:
                name_blocks[(claim.namespace_name, claim.normalized_value)].add(normalized_name)
    return name_blocks
