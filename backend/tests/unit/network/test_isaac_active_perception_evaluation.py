from __future__ import annotations

import json
import signal
import subprocess
from pathlib import Path

import pytest

from integrations.isaac_sim.acceptance_request import OBSERVER_ID, SECONDARY_OBSERVER_ID
from integrations.isaac_sim.acceptance_world_inputs import ENVIRONMENT_ID
from integrations.isaac_sim.validate_active_perception_evaluation import (
    SCHEMA,
    _run_arm,
    compare_runs,
)


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def _arm(
    root: Path,
    *,
    mode: str,
    target_rows: list[dict],
    moving_observers: int,
    evaluation_target: str = "environment",
    payload_error_m: float = 0.01,
) -> None:
    directory = root / mode
    directory.mkdir()
    sensors = [
        {"active_viewpoint": {} if index < moving_observers else None}
        for index in range(2)
    ]
    _write_json(
        directory / "acceptance.json",
        {
            "belief_snapshot_sha256": "a" * 64,
            "controller_result": {"line_of_sight_sensor": sensors},
            "evaluator_world_sha256": "b" * 64,
            "evaluation_target": evaluation_target,
            "observation_count": len(target_rows),
            "perception_mode": mode,
            "position_error_m": payload_error_m,
            "source_revision": "c" * 40,
            "status": "passed",
            "world_assets_sha256": "d" * 64,
        },
    )
    request = {
        "parameters": {
            "line_of_sight_sensor": [
                {"observer_role": "primary", "measurement_model": {"seed": 1}},
                {"observer_role": "secondary", "measurement_model": {"seed": 2}},
            ]
        }
    }
    if mode == "active":
        for sensor in request["parameters"]["line_of_sight_sensor"]:
            sensor["active_viewpoint"] = {"candidate_count": 8}
    _write_json(directory / "request.json", request)
    events = [json.dumps({"kind": "progress"})]
    events.extend(
        json.dumps({"kind": "observation", "observation": row}) for row in target_rows
    )
    (directory / "events.jsonl").write_text("\n".join(events) + "\n", encoding="utf-8")


def test_comparison_proves_controlled_active_perception_gain(tmp_path: Path) -> None:
    _arm(tmp_path, mode="fixed", target_rows=[], moving_observers=0)
    _arm(
        tmp_path,
        mode="active",
        moving_observers=2,
        target_rows=[
            {
                "identity_candidates": [
                    {"entity_id": ENVIRONMENT_ID, "likelihood": 0.55}
                ],
                "observer_entity_id": OBSERVER_ID,
                "position_m": [0.82, -0.72, 0.2],
            },
            {
                "entity_id": ENVIRONMENT_ID,
                "observer_entity_id": SECONDARY_OBSERVER_ID,
                "position_m": [0.81, -0.71, 0.21],
            },
        ],
    )

    comparison = compare_runs(tmp_path)

    assert comparison["schema"] == SCHEMA
    assert comparison["status"] == "passed"
    assert comparison["fixed"]["localized_target"] is False
    assert comparison["active"]["target_observation_count"] == 2
    assert comparison["outcome"]["additional_target_observations"] == 2


def test_comparison_rejects_uncontrolled_request_difference(tmp_path: Path) -> None:
    _arm(tmp_path, mode="fixed", target_rows=[], moving_observers=0)
    _arm(tmp_path, mode="active", target_rows=[], moving_observers=2)
    request_path = tmp_path / "active" / "request.json"
    request = json.loads(request_path.read_text(encoding="utf-8"))
    request["parameters"]["line_of_sight_sensor"][0]["measurement_model"]["seed"] = 99
    _write_json(request_path, request)

    with pytest.raises(ValueError, match="beyond active-viewpoint policy"):
        compare_runs(tmp_path)


def test_comparison_requires_physical_gain_for_payload_replan(tmp_path: Path) -> None:
    _arm(
        tmp_path,
        mode="fixed",
        target_rows=[],
        moving_observers=0,
        evaluation_target="payload-replan",
        payload_error_m=0.7,
    )
    _arm(
        tmp_path,
        mode="active",
        moving_observers=2,
        evaluation_target="payload-replan",
        payload_error_m=0.02,
        target_rows=[
            {
                "entity_id": "20000000-0000-4000-8000-000000000002",
                "observer_entity_id": observer_id,
                "position_m": [0.48, 0.12, 0.0258],
            }
            for observer_id in (OBSERVER_ID, SECONDARY_OBSERVER_ID)
        ],
    )

    comparison = compare_runs(tmp_path, evaluation_target="payload-replan")

    assert comparison["outcome"]["payload_error_improvement_m"] == pytest.approx(0.68)


def test_arm_timeout_terminates_the_complete_validator_process_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Process:
        pid = 4321
        returncode = None
        waits = 0

        def wait(self, timeout: float) -> int:
            self.waits += 1
            if self.waits == 1:
                raise subprocess.TimeoutExpired("validator", timeout)
            return 0

    process = Process()
    signals: list[tuple[int, signal.Signals]] = []
    monkeypatch.setattr(subprocess, "Popen", lambda *_args, **_kwargs: process)
    monkeypatch.setattr(
        "integrations.isaac_sim.validate_active_perception_evaluation.os.killpg",
        lambda pid, sent_signal: signals.append((pid, sent_signal)),
    )

    with pytest.raises(RuntimeError, match="exceeded its timeout"):
        _run_arm(
            validator=Path("validator.py"),
            output_dir=tmp_path / "fixed",
            mode="fixed",
            isaac_python=Path("isaac-python"),
            timeout_seconds=1,
        )

    assert signals == [(4321, signal.SIGTERM)]
