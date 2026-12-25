from __future__ import annotations

import json
from pathlib import Path

import pytest

from integrations.isaac_sim.bridge_cli import RUNNER_OPTIONS
from integrations.isaac_sim.world_observe import _write_report
from integrations.isaac_sim.world_observe_contract import (
    TASK_TYPE,
    parse_world_observation_spec,
)


def _request(**parameters: object) -> dict[str, object]:
    return {
        "task_type": TASK_TYPE,
        "parameters": {
            "line_of_sight_sensor": {"observer_role": "sensors"},
            **parameters,
        },
    }


def test_world_observation_contract_uses_a_bounded_frame_default() -> None:
    spec = parse_world_observation_spec(_request())

    assert spec.observation_frames == 60
    assert RUNNER_OPTIONS[TASK_TYPE] == (
        "world_observe_runner",
        "--world-observe-runner",
        "world_observe.py",
    )


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"task_type": TASK_TYPE, "parameters": {}}, "requires line_of_sight_sensor"),
        (_request(observation_frames=0), "between 1 and 10000"),
        (_request(observation_frames=True), "between 1 and 10000"),
        (_request(unreviewed_mode=True), "unsupported fields"),
    ],
)
def test_world_observation_contract_rejects_missing_or_unbounded_inputs(
    payload: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        parse_world_observation_spec(payload)


def test_world_observation_report_declares_the_exact_predeclaration_payload(
    tmp_path: Path,
) -> None:
    result = {"controller": "OntologySensorFleet", "environment_observation_count": 2}

    declaration = _write_report(tmp_path, result)
    content = (tmp_path / "outputs" / "task-report.json").read_bytes()

    assert json.loads(content) == result
    assert declaration["size_bytes"] == len(content)
    assert declaration["path"] == "outputs/task-report.json"
