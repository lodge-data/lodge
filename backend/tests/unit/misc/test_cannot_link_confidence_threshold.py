"""A distinct verdict is recorded automatically once it is confident enough.

The old control was ``learned_scorer_disable_cannot_link``, a boolean: either
every distinct verdict was applied or every one was parked for a human,
regardless of how sure the adjudicator was. On the archive corpus the parked side
meant ~192,000 decisions queued for review, including "2nd Lieutenant" vs
"First Lieutenant" at 0.999 -- a pair no human needs to arbitrate.
"""

from __future__ import annotations

import pytest

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.candidates.merge_policy import (
    DEFAULT_CANNOT_LINK_MIN_CONFIDENCE,
    cannot_link_min_confidence,
)

pytestmark = pytest.mark.unit


def _contract(**metadata: object) -> EntityResolutionContract:
    return EntityResolutionContract(
        entity_type_name="world_object",
        strategy="probabilistic_auto",
        metadata_json=dict(metadata),
    )


def test_absent_policy_applies_every_distinct_verdict() -> None:
    """Matches auto_apply_confidence's default: 0.0 automates everything."""

    assert cannot_link_min_confidence(_contract()) == DEFAULT_CANNOT_LINK_MIN_CONFIDENCE
    assert DEFAULT_CANNOT_LINK_MIN_CONFIDENCE == 0.0


def test_the_threshold_is_read_from_the_contract() -> None:
    contract = _contract(learned_scorer_cannot_link_min_confidence=0.95)
    assert cannot_link_min_confidence(contract) == 0.95


def test_a_string_threshold_is_accepted() -> None:
    """JSONB round-trips and hand-authored policy both produce strings."""

    assert (
        cannot_link_min_confidence(_contract(learned_scorer_cannot_link_min_confidence="0.95"))
        == 0.95
    )


def test_unparseable_policy_falls_back_instead_of_raising() -> None:
    """This is read per pair on the candidate hot path. A malformed value is not
    a reason to kill a shard mid-run."""

    contract = _contract(learned_scorer_cannot_link_min_confidence="not-a-number")
    assert cannot_link_min_confidence(contract) == DEFAULT_CANNOT_LINK_MIN_CONFIDENCE


def test_a_threshold_above_one_parks_every_distinct() -> None:
    """How the retired boolean is expressed now that it is gone: no confidence
    can reach it, so every distinct verdict goes to review."""

    contract = _contract(learned_scorer_cannot_link_min_confidence=1.01)
    assert cannot_link_min_confidence(contract) > 1.0
