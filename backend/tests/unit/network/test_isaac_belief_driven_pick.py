from __future__ import annotations

import numpy as np
import pytest

from integrations.isaac_sim.belief_driven_pick import (
    BeliefPoseView,
    PoseEvidence,
    pre_action_perception_config,
)


def test_pose_evidence_selects_highest_confidence_without_hidden_truth() -> None:
    evidence = PoseEvidence("target")
    evidence.retain(_observation("other", 1.0, [9.0, 9.0, 9.0]))
    evidence.retain(_observation("target", 0.8, [0.4, 0.1, 0.02]))
    evidence.retain(_observation("target", 0.9, [0.48, 0.12, 0.03]))

    selected = evidence.selected()

    assert selected is not None
    assert selected["position_m"] == [0.48, 0.12, 0.03]
    assert len(evidence.rows) == 2


def test_belief_pose_view_hides_physical_pose_until_grasp_calibration() -> None:
    class Array:
        def numpy(self):
            return np.asarray([[0.48, 0.12, 0.03]])

    class Physical:
        def get_world_poses(self):
            return Array(), "orientation"

        def set_world_poses(self, *args, **kwargs):
            return args, kwargs

    view = BeliefPoseView(Physical(), [0.4, 0.2, 0.03], np)

    assert view.get_world_poses()[0].numpy().tolist() == [[0.4, 0.2, 0.03]]
    view.use_physical_pose()
    assert view.get_world_poses()[0].numpy().tolist() == [[0.48, 0.12, 0.03]]


def test_pre_action_perception_resolves_one_ontology_role() -> None:
    config = pre_action_perception_config(
        {"parameters": {"pre_action_perception": {"target_role": "payload", "frames": 60}}},
        {"roles": {"payload": ["target"]}},
    )

    assert config is not None
    assert config.target_entity_id == "target"
    assert config.frames == 60

    with pytest.raises(ValueError, match="one entity"):
        pre_action_perception_config(
            {
                "parameters": {
                    "pre_action_perception": {"target_role": "payload", "frames": 60}
                }
            },
            {"roles": {"payload": ["one", "two"]}},
        )


def _observation(entity_id: str, confidence: float, position: list[float]) -> dict:
    return {
        "entity_id": entity_id,
        "observer_entity_id": "observer",
        "confidence": confidence,
        "position_m": position,
    }
