from __future__ import annotations

import pytest

from integrations.isaac_sim.spatial_visual_evidence import (
    ArticulationEvidenceRecorder,
    EntityTrajectoryRecorder,
    LocalNodePose,
    spatial_contact_event,
)


def test_records_duration_spanning_local_link_motion() -> None:
    positions = iter((0.0, 0.25))
    recorder = ArticulationEvidenceRecorder(
        entity_id="robot-1",
        node_paths=[["H1", "left_hip"]],
        read_pose=lambda _path: LocalNodePose(
            position_m=(next(positions), 0, 0),
            orientation_quaternion_xyzw=(0, 0, 0, 1),
        ),
    )

    recorder.append(0)
    recorder.append(2)

    assert recorder.as_payload(duration_seconds=2) == {
        "entity_id": "robot-1",
        "nodes": [
            {
                "node_path": ["H1", "left_hip"],
                "samples": [
                    {
                        "offset_seconds": 0,
                        "position_m": [0.0, 0, 0],
                        "orientation_quaternion_xyzw": [0, 0, 0, 1],
                    },
                    {
                        "offset_seconds": 2,
                        "position_m": [0.25, 0, 0],
                        "orientation_quaternion_xyzw": [0, 0, 0, 1],
                    },
                ],
            }
        ],
    }


def test_replaces_same_time_sample_and_rejects_incomplete_visual_evidence() -> None:
    recorder = ArticulationEvidenceRecorder(
        entity_id="robot-1",
        node_paths=[["H1", "left_hip"]],
        read_pose=lambda _path: LocalNodePose(
            position_m=(0, 0, 0),
            orientation_quaternion_xyzw=(0, 0, 0, 1),
        ),
    )
    recorder.append(0)
    recorder.append(0)
    assert recorder.sample_count == 1
    with pytest.raises(ValueError, match="at least two"):
        recorder.as_payload(duration_seconds=1)


def test_rejects_non_normalized_visual_pose() -> None:
    with pytest.raises(ValueError, match="normalized"):
        LocalNodePose(
            position_m=(0, 0, 0),
            orientation_quaternion_xyzw=(0, 0, 0, 2),
        )


def test_records_synchronized_entity_trajectories() -> None:
    positions = iter((0.0, 0.5))
    recorder = EntityTrajectoryRecorder(
        {
            "payload-1": lambda: LocalNodePose(
                position_m=(next(positions), 0, 1),
                orientation_quaternion_xyzw=(0, 0, 0, 1),
            )
        }
    )

    recorder.append(0)
    recorder.append(1)

    assert recorder.as_payload(duration_seconds=1)[0]["samples"][-1]["position_m"] == [
        0.5,
        0,
        1,
    ]


def test_normalizes_measured_contact_vectors() -> None:
    event = spatial_contact_event(
        offset_seconds=0.5,
        entity_ids=("robot-1", "payload-1"),
        position_m=(1, 2, 3),
        normal_xyz=(0, 0, 2),
        impulse_xyz=(3, 4, 0),
        kind="grasp",
    )

    assert event == {
        "offset_seconds": 0.5,
        "entity_ids": ["robot-1", "payload-1"],
        "position_m": [1.0, 2.0, 3.0],
        "normal_xyz": [0.0, 0.0, 1.0],
        "impulse_newton_seconds": 5.0,
        "kind": "grasp",
    }
