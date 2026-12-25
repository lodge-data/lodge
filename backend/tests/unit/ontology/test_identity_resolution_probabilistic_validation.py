"""Structural auto-merge guards for a ``same_entity`` verdict.

There is no numeric score any more: the adjudicator decides identity
categorically, and ``probabilistic_pair_auto_merge_validation`` only gates
whether an already-decided ``same_entity`` is safe to auto-apply or must be held
for human review (strategy, person policy, shared/ambiguous weak identifiers).
"""

from __future__ import annotations

import pytest

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    EntityResolutionContract,
)
from backend.modules.ontology.identity_resolution.candidates.probabilistic_validation import (
    only_soft_auto_merge_blocks,
    probabilistic_pair_auto_merge_validation,
)

pytestmark = pytest.mark.unit


def _contract(
    *,
    strategy: str = RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    weak_identifier_namespaces: list[str] | None = None,
    cluster_validation_policy: dict | None = None,
) -> EntityResolutionContract:
    return EntityResolutionContract(
        entity_type_name="organization",
        strategy=strategy,
        weak_identifier_namespaces=weak_identifier_namespaces or [],
        cluster_validation_policy=cluster_validation_policy or {},
    )


def test_clean_organization_same_entity_is_allowed() -> None:
    # No weak namespaces, probabilistic_auto strategy, non-person type: a
    # same_entity verdict auto-applies with no structural blocks.
    validation = probabilistic_pair_auto_merge_validation(
        _contract(),
        left_entity_type="organization",
        right_entity_type="organization",
        same_rigid_family=True,
        shared_weak_claims=set(),
        weak_claim_name_blocks={},
    )
    assert validation.allowed is True
    assert validation.blocked_reasons == []


def test_non_probabilistic_strategy_blocks() -> None:
    validation = probabilistic_pair_auto_merge_validation(
        _contract(strategy=RESOLUTION_STRATEGY_DETERMINISTIC_ONLY),
        left_entity_type="organization",
        right_entity_type="organization",
        same_rigid_family=True,
        shared_weak_claims=set(),
        weak_claim_name_blocks={},
    )
    assert validation.allowed is False
    assert "strategy_not_probabilistic_auto" in validation.blocked_reasons


def test_different_rigid_families_are_held_for_review() -> None:
    validation = probabilistic_pair_auto_merge_validation(
        _contract(),
        left_entity_type="organization",
        right_entity_type="place",
        same_rigid_family=False,
        shared_weak_claims=set(),
        weak_claim_name_blocks={},
    )
    assert validation.allowed is False
    assert "different_rigid_family" in validation.blocked_reasons


def test_component_consensus_cannot_override_ontology_boundaries() -> None:
    assert only_soft_auto_merge_blocks(["missing_shared_weak_identifier"]) is True
    assert only_soft_auto_merge_blocks(["different_rigid_family"]) is False
    assert only_soft_auto_merge_blocks(["person_probabilistic_auto_merge_disabled"]) is False


def test_person_auto_merge_held_unless_policy_opts_in() -> None:
    # Person/author merges are withheld for review by default...
    held = probabilistic_pair_auto_merge_validation(
        _contract(),
        left_entity_type="person",
        right_entity_type="person",
        same_rigid_family=True,
        shared_weak_claims=set(),
        weak_claim_name_blocks={},
    )
    assert held.allowed is False
    assert "person_probabilistic_auto_merge_disabled" in held.blocked_reasons

    # ...and only auto-apply when the contract policy explicitly enables it.
    allowed = probabilistic_pair_auto_merge_validation(
        _contract(cluster_validation_policy={"person_probabilistic_auto_merge": True}),
        left_entity_type="author",
        right_entity_type="author",
        same_rigid_family=True,
        shared_weak_claims=set(),
        weak_claim_name_blocks={},
    )
    assert allowed.allowed is True
    assert allowed.blocked_reasons == []


def test_missing_shared_weak_identifier_blocks_name_only_merge() -> None:
    # A contract with weak identifier namespaces requires a shared weak claim to
    # auto-merge: a name-only same_entity is held for review by default.
    blocked = probabilistic_pair_auto_merge_validation(
        _contract(weak_identifier_namespaces=["email"]),
        left_entity_type="organization",
        right_entity_type="organization",
        same_rigid_family=True,
        shared_weak_claims=set(),
        weak_claim_name_blocks={},
    )
    assert blocked.allowed is False
    assert "missing_shared_weak_identifier" in blocked.blocked_reasons

    # The policy can opt into name-only auto-merge.
    allowed = probabilistic_pair_auto_merge_validation(
        _contract(
            weak_identifier_namespaces=["email"],
            cluster_validation_policy={"allow_name_only_probabilistic_auto_merge": True},
        ),
        left_entity_type="organization",
        right_entity_type="organization",
        same_rigid_family=True,
        shared_weak_claims=set(),
        weak_claim_name_blocks={},
    )
    assert allowed.allowed is True
    assert allowed.blocked_reasons == []


def test_shared_weak_identifier_satisfies_the_guard() -> None:
    claim = ("email", "info@acme.test")
    validation = probabilistic_pair_auto_merge_validation(
        _contract(weak_identifier_namespaces=["email"]),
        left_entity_type="organization",
        right_entity_type="organization",
        same_rigid_family=True,
        shared_weak_claims={claim},
        weak_claim_name_blocks={claim: {"acme"}},
    )
    assert validation.allowed is True
    assert validation.blocked_reasons == []


def test_ambiguous_weak_identifier_name_block_blocks() -> None:
    # A shared weak identifier that spans more than one name block (e.g. a shared
    # phone reused across two differently-named orgs) is ambiguous: held for review.
    claim = ("phone", "555-0100")
    blocked = probabilistic_pair_auto_merge_validation(
        _contract(weak_identifier_namespaces=["phone"]),
        left_entity_type="organization",
        right_entity_type="organization",
        same_rigid_family=True,
        shared_weak_claims={claim},
        weak_claim_name_blocks={claim: {"acme", "globex"}},
    )
    assert blocked.allowed is False
    assert "ambiguous_weak_identifier_name_block" in blocked.blocked_reasons

    # The policy can opt into auto-merging on an ambiguous shared identifier.
    allowed = probabilistic_pair_auto_merge_validation(
        _contract(
            weak_identifier_namespaces=["phone"],
            cluster_validation_policy={"allow_ambiguous_weak_identifier_auto_merge": True},
        ),
        left_entity_type="organization",
        right_entity_type="organization",
        same_rigid_family=True,
        shared_weak_claims={claim},
        weak_claim_name_blocks={claim: {"acme", "globex"}},
    )
    assert allowed.allowed is True
    assert allowed.blocked_reasons == []


def test_multiple_structural_blocks_accumulate() -> None:
    # Every failing guard is reported, not just the first.
    claim = ("phone", "555-0100")
    validation = probabilistic_pair_auto_merge_validation(
        _contract(
            strategy=RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
            weak_identifier_namespaces=["phone"],
        ),
        left_entity_type="person",
        right_entity_type="person",
        same_rigid_family=True,
        shared_weak_claims={claim},
        weak_claim_name_blocks={claim: {"jane smith", "john smith"}},
    )
    assert validation.allowed is False
    assert set(validation.blocked_reasons) == {
        "strategy_not_probabilistic_auto",
        "person_probabilistic_auto_merge_disabled",
        "ambiguous_weak_identifier_name_block",
    }
