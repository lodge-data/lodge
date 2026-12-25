from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from integrations.isaac_sim.cumotion_scene_planner import (
    CollisionFreePlanError,
    CumotionScenePlanner,
    _ensure_collision_scale_ops,
)


class _Array:
    def __init__(self, value):
        self._value = np.asarray(value)

    def numpy(self):
        return self._value


class _Articulation:
    dof_names = ["joint_1", "joint_2", "finger"]

    def __init__(self) -> None:
        self.requested_indices = None
        self.applied = None

    def get_dof_indices(self, names):
        assert names == ["joint_1", "joint_2"]
        return _Array([0, 1])

    def get_dof_positions(self, *, dof_indices):
        self.requested_indices = dof_indices.tolist()
        return _Array([[0.1, -0.2]])

    def get_world_poses(self):
        return _Array([[1.0, 2.0, 3.0]]), _Array([[1.0, 0.0, 0.0, 0.0]])

    def set_dof_position_targets(self, *, positions, dof_indices) -> None:
        self.applied = (positions, dof_indices)


class _WorldBinding:
    def __init__(self) -> None:
        self.world = SimpleNamespace(update_world_to_robot_root_transforms=self._update)
        self.base_pose = None
        self.synchronized = False

    def _update(self, *, poses) -> None:
        self.base_pose = poses

    def get_world_interface(self):
        return self.world

    def synchronize_transforms(self) -> None:
        self.synchronized = True


class _Path:
    def __init__(self) -> None:
        self.conversion = None

    def get_waypoints_count(self) -> int:
        return 4

    def to_minimal_time_joint_trajectory(self, **kwargs):
        self.conversion = kwargs
        joints = SimpleNamespace(positions=[0.3, 0.4], position_indices=[0, 1])
        return SimpleNamespace(
            duration=1.25,
            get_target_state=lambda _time: SimpleNamespace(joints=joints),
        )


class _Planner:
    def __init__(self, path) -> None:
        self.path = path
        self.request = None
        self.translation_request = None

    def plan_to_pose_target(self, **kwargs):
        self.request = kwargs
        return self.path

    def plan_to_translation_target(self, **kwargs):
        self.translation_request = kwargs
        return self.path


def _create(path):
    articulation = _Articulation()
    binding = _WorldBinding()
    planner = _Planner(path)
    subject = CumotionScenePlanner(
        articulation=articulation,
        robot_config=SimpleNamespace(controlled_joint_names=["joint_1", "joint_2"]),
        world_binding=binding,
        planner=planner,
        tool_frame="tool_center",
        obstacle_safety_tolerance_m=0.03,
        maximum_velocities=[1.0, 2.0],
        maximum_accelerations=[3.0, 4.0],
    )
    return subject, articulation, binding, planner


def test_plans_from_measured_state_against_synchronized_world() -> None:
    path = _Path()
    subject, articulation, binding, planner = _create(path)

    motion = subject.plan_to_pose(
        position_m=[0.4, 0.5, 0.6],
        orientation_wxyz=[2.0, 0.0, 0.0, 0.0],
    )

    assert articulation.requested_indices == [0, 1]
    assert binding.base_pose is not None
    assert binding.synchronized is True
    np.testing.assert_allclose(planner.request["q_initial"], [0.1, -0.2])
    np.testing.assert_allclose(planner.request["position"], [0.4, 0.5, 0.6])
    np.testing.assert_allclose(planner.request["orientation"], [1.0, 0.0, 0.0, 0.0])
    np.testing.assert_allclose(path.conversion["max_velocities"], [1.0, 2.0])
    np.testing.assert_allclose(path.conversion["max_accelerations"], [3.0, 4.0])
    assert path.conversion["robot_joint_space"] == articulation.dof_names
    assert path.conversion["active_joints"] == ["joint_1", "joint_2"]
    assert motion.waypoint_count == 4
    assert motion.duration_seconds == 1.25
    assert motion.controlled_joint_names == ("joint_1", "joint_2")

    subject.apply_target(motion, time_seconds=4.0)
    assert articulation.applied == ([0.3, 0.4], [0, 1])
    diagnostics = subject.control_diagnostics()
    assert diagnostics["controlled_joint_names"] == ["joint_1", "joint_2"]
    assert diagnostics["tool_frame"] == "tool_center"
    assert diagnostics["obstacle_safety_tolerance_m"] == 0.03
    assert diagnostics["measured_joint_positions"] == [0.1, -0.2]
    assert diagnostics["last_target_positions"] == [0.3, 0.4]
    assert diagnostics["last_target_indices"] == [0, 1]
    assert diagnostics["maximum_joint_error"] == pytest.approx(0.6)
    assert subject.maximum_joint_tracking_error() == pytest.approx(0.6)


def test_fails_closed_when_no_collision_free_path_exists() -> None:
    subject, _articulation, binding, _planner = _create(None)

    with pytest.raises(CollisionFreePlanError, match="no collision-free path") as failure:
        subject.plan_to_pose(
            position_m=[0.4, 0.5, 0.6],
            orientation_wxyz=[1.0, 0.0, 0.0, 0.0],
        )

    message = str(failure.value)
    assert "target_position_m=[0.4, 0.5, 0.6]" in message
    assert "target_orientation_wxyz=[1.0, 0.0, 0.0, 0.0]" in message
    assert "initial_joint_positions=[0.1, -0.2]" in message
    assert "tool_frame='tool_center'" in message
    assert "obstacle_safety_tolerance_m=0.03" in message
    assert binding.synchronized is True


def test_uses_translation_planning_when_orientation_is_unconstrained() -> None:
    subject, _articulation, _binding, planner = _create(_Path())

    subject.plan_to_pose(
        position_m=[0.4, 0.5, 0.6],
        orientation_wxyz=None,
    )

    assert planner.request is None
    np.testing.assert_allclose(planner.translation_request["q_initial"], [0.1, -0.2])
    np.testing.assert_allclose(
        planner.translation_request["translation_target"], [0.4, 0.5, 0.6]
    )


@pytest.mark.parametrize(
    ("position", "orientation", "message"),
    [
        ([0.0, float("nan"), 0.0], [1.0, 0.0, 0.0, 0.0], "target position"),
        ([0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 0.0], "cannot be zero"),
    ],
)
def test_rejects_invalid_pose_targets(position, orientation, message) -> None:
    subject, _articulation, _binding, _planner = _create(_Path())

    with pytest.raises(ValueError, match=message):
        subject.plan_to_pose(position_m=position, orientation_wxyz=orientation)


def test_requires_limits_for_every_controlled_joint() -> None:
    with pytest.raises(ValueError, match="velocity limits"):
        CumotionScenePlanner(
            articulation=_Articulation(),
            robot_config=SimpleNamespace(controlled_joint_names=["joint_1", "joint_2"]),
            world_binding=_WorldBinding(),
            planner=_Planner(_Path()),
            tool_frame="tool_center",
            obstacle_safety_tolerance_m=0.03,
            maximum_velocities=[1.0],
            maximum_accelerations=[1.0, 1.0],
        )


def test_authors_only_missing_identity_scale_ops_for_world_binding() -> None:
    class Prim:
        def __init__(
            self,
            path,
            properties,
            *,
            parent=None,
            instance=False,
            instance_proxy=False,
        ):
            self.path = path
            self.properties = list(properties)
            self.parent = parent
            self.instance = instance
            self.instance_proxy = instance_proxy

        def GetPropertyNames(self):
            return self.properties

        def GetParent(self):
            return self.parent

        def GetPath(self):
            return self.path

        def IsValid(self):
            return True

        def IsInstance(self):
            return self.instance

        def IsInstanceProxy(self):
            return self.instance_proxy

        def SetInstanceable(self, value):
            assert value is False
            self.instance = False
            deinstanced.append(self.path)
            for prim in prims.values():
                if prim.parent is self:
                    prim.instance_proxy = False
            return True

    class ScaleOp:
        def __init__(self, prim):
            self.prim = prim

        def Set(self, value):
            self.prim.properties.append("xformOp:scale")
            authored.append((self.prim, value))

    class Xformable:
        def __init__(self, prim):
            self.prim = prim

        def AddScaleOp(self):
            return ScaleOp(self.prim)

    instance = Prim("/asset", [], instance=True)
    missing = Prim(
        "/asset/missing",
        ["xformOp:transform"],
        parent=instance,
        instance_proxy=True,
    )
    existing = Prim("/existing", ["xformOp:scale", "xformOp:translate"])
    prims = {"/asset/missing": missing, "/existing": existing}
    stage = SimpleNamespace(GetPrimAtPath=prims.__getitem__)
    authored = []
    deinstanced = []

    _ensure_collision_scale_ops(
        ["/asset/missing", "/existing"],
        stage=stage,
        xformable_factory=Xformable,
        identity_scale=(1.0, 1.0, 1.0),
    )

    assert authored == [(missing, (1.0, 1.0, 1.0))]
    assert deinstanced == ["/asset"]
    assert missing.properties == ["xformOp:transform", "xformOp:scale"]
    assert existing.properties == ["xformOp:scale", "xformOp:translate"]
