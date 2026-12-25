from __future__ import annotations

import pytest

from integrations.isaac_sim.franka_visual_evidence import FrankaTransferVisualEvidence


class _Array:
    def __init__(self, rows: list[list[float]]) -> None:
        self._rows = rows

    def numpy(self) -> _Array:
        return self

    def __getitem__(self, index: int) -> _Array:
        return _Array([self._rows[index]])

    def tolist(self) -> list[float] | list[list[float]]:
        return self._rows[0] if len(self._rows) == 1 else self._rows


class _Rigid:
    def __init__(self, x_m: float) -> None:
        self.x_m = x_m

    def get_world_poses(self) -> tuple[_Array, _Array]:
        return _Array([[self.x_m, 0.0, 0.0]]), _Array([[1.0, 0.0, 0.0, 0.0]])


def test_builds_measured_transfer_trajectory_and_grasp_contact() -> None:
    robot = _Rigid(0.0)
    payload = _Rigid(0.5)
    evidence = FrankaTransferVisualEvidence(
        manipulator_entity_id="robot-1",
        payload_entity_id="payload-1",
        robot=robot,
        payload_rigid=payload,
        physics_dt_seconds=0.1,
        maximum_steps=10,
    )
    payload.x_m = 1.0
    evidence.record_step(1)
    evidence.record_contact(
        step=1,
        classification="payload_grasp",
        points=[
            {
                "position_m": [0.75, 0.0, 0.0],
                "normal": [0.0, 0.0, 2.0],
                "impulse": [0.0, 3.0, 4.0],
            }
        ],
    )

    outcome = evidence.outcome(frame_entity_id="room-1", steps=1)

    assert outcome["schema"] == "lodge.spatial-outcome.v2"
    assert outcome["trajectories"][1]["samples"][-1]["position_m"] == [1.0, 0.0, 0.0]
    assert outcome["contacts"] == [
        {
            "offset_seconds": pytest.approx(0.1),
            "entity_ids": ["robot-1", "payload-1"],
            "position_m": [0.75, 0.0, 0.0],
            "normal_xyz": [0.0, 0.0, 1.0],
            "impulse_newton_seconds": 5.0,
            "kind": "grasp",
        }
    ]
