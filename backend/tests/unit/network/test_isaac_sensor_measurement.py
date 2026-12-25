from __future__ import annotations

import pytest

from integrations.isaac_sim.sensor_measurement import (
    MeasurementModelConfig,
    apply_position_noise,
    measurement_decision,
    parse_measurement_model,
)


def test_measurement_decisions_are_deterministic_and_source_specific() -> None:
    config = MeasurementModelConfig(
        seed=41,
        dropout_probability=0.25,
        position_noise_max_m=0.03,
    )

    first = measurement_decision(
        config,
        observer_entity_id="observer-a",
        sample_sequence=7,
        entity_id="target",
    )
    replay = measurement_decision(
        config,
        observer_entity_id="observer-a",
        sample_sequence=7,
        entity_id="target",
    )
    other_source = measurement_decision(
        config,
        observer_entity_id="observer-b",
        sample_sequence=7,
        entity_id="target",
    )

    assert replay == first
    assert first.dropped is False
    assert first.position_noise_m == pytest.approx(
        [0.0052157949414304, -0.0148305634867642, 0.0009531749964116898]
    )
    assert other_source.dropped is True
    assert other_source.position_noise_m == pytest.approx(
        [0.015372347237057207, 0.023913167555344835, -0.027490684710227923]
    )


def test_default_measurement_model_preserves_exact_observations() -> None:
    config = parse_measurement_model(None, max_range_m=2.0)
    observation = {"position_m": [1.0, 2.0, 3.0]}
    decision = measurement_decision(
        config,
        observer_entity_id="observer",
        sample_sequence=1,
        entity_id="target",
    )

    apply_position_noise(observation, decision.position_noise_m)

    assert decision.dropped is False
    assert observation["position_m"] == [1.0, 2.0, 3.0]
    assert config.report() == {
        "kind": "none",
        "seed": None,
        "dropout_probability": 0.0,
        "position_noise_max_m": 0.0,
    }


def test_position_noise_is_applied_to_the_raw_sensor_measurement() -> None:
    observation = {"position_m": [1.0, 2.0, 3.0]}

    apply_position_noise(observation, (0.01, -0.02, 0.03))

    assert observation["position_m"] == pytest.approx([1.01, 1.98, 3.03])


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({}, "seed"),
        ({"seed": True}, "seed"),
        ({"seed": -1}, "seed"),
        ({"seed": 1, "dropout_probability": 1.1}, "dropout"),
        ({"seed": 1, "position_noise_max_m": 2.1}, "position noise"),
        ({"seed": 1, "unknown": 1}, "unsupported"),
    ],
)
def test_measurement_model_rejects_unbounded_or_implicit_configuration(
    raw: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        parse_measurement_model(raw, max_range_m=2.0)
