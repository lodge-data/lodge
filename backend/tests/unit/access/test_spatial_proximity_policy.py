"""The spatial_proximity inference mode and its radius."""

from __future__ import annotations

import uuid

import pytest

from backend.modules.ontology.relationship_types.inference_policy import (
    INFERENCE_MODE_SPATIAL_PROXIMITY,
    InvalidInferencePolicyError,
    normalize_relationship_inference_policy,
)


def test_spatial_proximity_requires_a_bounded_radius() -> None:
    with pytest.raises(InvalidInferencePolicyError, match="requires radius_km"):
        normalize_relationship_inference_policy({"mode": INFERENCE_MODE_SPATIAL_PROXIMITY})
    for bad in (0, -5, 5001, "far", True):
        with pytest.raises(InvalidInferencePolicyError):
            normalize_relationship_inference_policy(
                {"mode": INFERENCE_MODE_SPATIAL_PROXIMITY, "radius_km": bad}
            )
    policy = normalize_relationship_inference_policy(
        {"mode": INFERENCE_MODE_SPATIAL_PROXIMITY, "radius_km": "300"}
    )
    assert policy["mode"] == INFERENCE_MODE_SPATIAL_PROXIMITY
    assert policy["radius_km"] == 300.0


def test_other_modes_carry_no_radius_unless_given() -> None:
    assert normalize_relationship_inference_policy(None)["radius_km"] is None
    assert (
        normalize_relationship_inference_policy({"mode": "agent", "radius_km": 12})["radius_km"]
        == 12.0
    )


def test_entity_filters_accept_ranges_and_refuse_nonsense() -> None:
    policy = normalize_relationship_inference_policy(
        {
            "mode": INFERENCE_MODE_SPATIAL_PROXIMITY,
            "radius_km": 300,
            "from_entity_filters": {
                "magnitude": {"min": "4", "allow_missing": True},
                "hazard_type": "earthquake",
            },
        }
    )
    assert policy["from_entity_filters"] == {
        "magnitude": {"min": 4.0, "allow_missing": True},
        "hazard_type": "earthquake",
    }
    for bad in (
        {"magnitude": {}},
        {"magnitude": {"min": 5, "max": 4}},
        {"magnitude": {"min": "high"}},
        {"magnitude": {"floor": 4}},
        {"magnitude": {"min": 4, "allow_missing": "yes"}},
        {"magnitude": [4, 5]},
    ):
        with pytest.raises(InvalidInferencePolicyError):
            normalize_relationship_inference_policy({"mode": "agent", "from_entity_filters": bad})


def test_range_filters_match_numbers_and_honour_allow_missing() -> None:
    from backend.models.knowledge.entities import Entity
    from backend.modules.ontology.inferred_relationships.candidates import entity_matches_filters

    def hazard(**props):
        return Entity(
            project_id=uuid.uuid4(),
            entity_type="natural_hazard",
            canonical_name="h",
            properties=props,
        )

    floor = {"magnitude": {"min": 4.0, "allow_missing": False}}
    lenient = {"magnitude": {"min": 4.0, "allow_missing": True}}
    assert entity_matches_filters(hazard(magnitude=4.7), floor)
    assert entity_matches_filters(hazard(magnitude="4.0"), floor)
    assert not entity_matches_filters(hazard(magnitude=0.7), floor)
    assert not entity_matches_filters(hazard(magnitude="strong"), floor)
    assert not entity_matches_filters(hazard(severity="Severe"), floor)
    assert entity_matches_filters(hazard(severity="Severe"), lenient)
    assert entity_matches_filters(
        hazard(magnitude=6, hazard_type="earthquake"), {**floor, "hazard_type": "earthquake"}
    )
    assert not entity_matches_filters(
        hazard(magnitude=6, hazard_type="quake"), {**floor, "hazard_type": "earthquake"}
    )
    assert entity_matches_filters(
        hazard(magnitude=9), {"magnitude": {"min": 4.0, "max": 9.0, "allow_missing": False}}
    )
    assert not entity_matches_filters(
        hazard(magnitude=9.5), {"magnitude": {"max": 9.0, "allow_missing": False}}
    )
