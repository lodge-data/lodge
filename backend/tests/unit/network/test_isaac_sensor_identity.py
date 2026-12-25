from __future__ import annotations

import pytest

from integrations.isaac_sim.sensor_identity import (
    apply_identity_model,
    parse_identity_model,
)

FIRST_ID = "00000000-0000-4000-8000-000000000001"
SECOND_ID = "00000000-0000-4000-8000-000000000002"


def _model(**overrides: object) -> dict:
    candidate_set = {
        "detection_id": "camera-track-7",
        "candidates": [
            {"entity_id": FIRST_ID, "likelihood": 0.65},
            {"entity_id": SECOND_ID, "likelihood": 0.35},
        ],
        **overrides,
    }
    return {"candidate_sets": [candidate_set]}


def test_identity_model_obscures_source_identity_and_preserves_candidates() -> None:
    model = parse_identity_model(_model(), scene_entity_ids={FIRST_ID, SECOND_ID})
    candidate_set = model.candidate_set_for(FIRST_ID)
    observation = {"entity_id": FIRST_ID, "position_m": [1.0, 2.0, 3.0]}

    apply_identity_model(observation, candidate_set)

    assert "entity_id" not in observation
    assert observation == {
        "observation_kind": "ambiguous",
        "detection_id": "camera-track-7",
        "identity_candidates": [
            {"entity_id": FIRST_ID, "likelihood": 0.65},
            {"entity_id": SECOND_ID, "likelihood": 0.35},
        ],
        "position_m": [1.0, 2.0, 3.0],
    }
    assert model.candidate_set_for(SECOND_ID) == candidate_set
    assert model.report()["kind"] == "configured_candidate_sets_v1"


@pytest.mark.parametrize(
    ("model", "message"),
    [
        (
            _model(
                candidates=[
                    {"entity_id": FIRST_ID, "likelihood": 0.7},
                    {"entity_id": SECOND_ID, "likelihood": 0.4},
                ]
            ),
            "sum to one",
        ),
        (
            _model(
                candidates=[
                    {"entity_id": FIRST_ID, "likelihood": 0.5},
                    {"entity_id": FIRST_ID, "likelihood": 0.5},
                ]
            ),
            "repeat an entity",
        ),
        (
            _model(
                candidates=[
                    {"entity_id": FIRST_ID, "likelihood": 0.5},
                    {
                        "entity_id": "00000000-0000-4000-8000-000000000099",
                        "likelihood": 0.5,
                    },
                ]
            ),
            "outside the frozen world",
        ),
    ],
)
def test_identity_model_rejects_invalid_candidate_sets(model: dict, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_identity_model(model, scene_entity_ids={FIRST_ID, SECOND_ID})
