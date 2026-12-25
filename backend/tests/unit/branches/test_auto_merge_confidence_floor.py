"""A same-entity verdict must clear a confidence floor before it may merge.

The asymmetry this fixes ran the dangerous way round: a distinct verdict at
0.94 was parked for a human while a same-entity verdict at 0.29 merged straight
into the graph, and only the merge is irreversible.

The archive corpus is the worked example. The scorer rated ``C/FE`` against its own
China branch ``C/FE/CH`` at 0.335 and ``DCI`` against ``DCI/DD/C`` at 0.349 --
correctly doubtful, since these are parent and child org units. Nothing read
those numbers, so each merged and became a bridge edge, and transitive closure
welded the bridged clusters into a single 13,171-member component whose
canonical entity ended up carrying 9,944 aliases.
"""

from __future__ import annotations

import pytest

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.candidates.merge_policy import (
    DEFAULT_AUTO_MERGE_MIN_CONFIDENCE,
    auto_merge_min_confidence,
)

pytestmark = pytest.mark.unit


def _contract(**metadata: object) -> EntityResolutionContract:
    return EntityResolutionContract(
        entity_type_name="organization",
        strategy="probabilistic_auto",
        metadata_json=dict(metadata),
    )


def test_absent_policy_merges_every_same_entity_verdict() -> None:
    """Existing deployments keep their behaviour until they opt in."""

    assert auto_merge_min_confidence(_contract()) == DEFAULT_AUTO_MERGE_MIN_CONFIDENCE
    assert DEFAULT_AUTO_MERGE_MIN_CONFIDENCE == 0.0


def test_the_floor_is_read_from_the_contract() -> None:
    assert auto_merge_min_confidence(_contract(learned_scorer_auto_merge_min_confidence=0.9)) == 0.9


def test_a_string_floor_is_accepted() -> None:
    """JSONB round-trips and hand-authored policy both produce strings."""

    contract = _contract(learned_scorer_auto_merge_min_confidence="0.9")
    assert auto_merge_min_confidence(contract) == 0.9


def test_unparseable_policy_falls_back_instead_of_raising() -> None:
    """Read per pair on the candidate hot path; a malformed value must not kill
    a shard mid-run."""

    contract = _contract(learned_scorer_auto_merge_min_confidence="not-a-number")
    assert auto_merge_min_confidence(contract) == DEFAULT_AUTO_MERGE_MIN_CONFIDENCE


@pytest.mark.parametrize(
    ("left", "right", "confidence"),
    [
        ("C/CIC", "CIC", 0.295),
        ("C/FE", "C/FE/CH", 0.335),
        ("CI/OR", "CI", 0.336),
        ("DCI", "DCI/DD/C", 0.349),
        ("WH/SA/MOB/PM", "WH/SA/MOB", 0.358),
        ("FE", "FE/JKO-TOKYO", 0.363),
    ],
)
def test_the_real_jfk_bridge_pairs_fall_below_a_sane_floor(
    left: str, right: str, confidence: float
) -> None:
    """These exact pairs built the 13,171-member component.

    Every one is a parent org unit against its own sub-unit, and every one was
    scored well under 0.4. A floor anywhere in the usual range keeps them out
    of the graph.
    """

    contract = _contract(learned_scorer_auto_merge_min_confidence=0.9)
    assert confidence < auto_merge_min_confidence(contract), (left, right)


@pytest.mark.parametrize(
    ("left", "right", "confidence"),
    [
        ("FBI", "FBI", 1.0),
        ("White House", "White House", 1.0),
        ("OAS", "Organization of American States", 1.0),
        ("University of Miami", "University of Miami", 1.0),
    ],
)
def test_the_real_jfk_correct_merges_still_clear_the_floor(
    left: str, right: str, confidence: float
) -> None:
    """The floor must not cost the merges the scorer got right."""

    contract = _contract(learned_scorer_auto_merge_min_confidence=0.9)
    assert confidence >= auto_merge_min_confidence(contract), (left, right)
