from __future__ import annotations

import pytest

from integrations.isaac_sim.isaac_visual_nodes import IsaacVisualNodeReader


class _Quaternion:
    def GetImaginary(self) -> tuple[float, float, float]:
        return (0.0, 0.0, 0.7071068)

    def GetReal(self) -> float:
        return 0.7071068


class _Matrix:
    def ExtractTranslation(self) -> tuple[float, float, float]:
        return (1.0, 2.0, 3.0)

    def ExtractRotationQuat(self) -> _Quaternion:
        return _Quaternion()


class _XformCache:
    def ComputeRelativeTransform(self, prim: object, root: object) -> tuple[_Matrix, bool]:
        assert prim is not root
        return _Matrix(), False


class _Geom:
    XformCache = _XformCache


class _RuntimeRigid:
    def __init__(self, *, paths: list[str]) -> None:
        assert paths == ["/World/H1/pelvis"]

    def get_world_poses(self) -> tuple[list[list[float]], list[list[float]]]:
        return [[1.0, 2.0, 3.0]], [[0.7071068, 0.0, 0.0, 0.7071068]]


class _Prim:
    def __init__(self, name: str, *, rigid: bool = False) -> None:
        self._name = name
        self._rigid = rigid
        self._children: dict[str, _Prim] = {}

    def add(self, child: _Prim) -> _Prim:
        self._children[child._name] = child
        return child

    def GetName(self) -> str:
        return self._name

    def GetPath(self) -> str:
        return f"/World/H1/{self._name}"

    def GetChild(self, name: str) -> _Prim | None:
        return self._children.get(name)

    def HasAPI(self, _api: object) -> bool:
        return self._rigid

    def IsValid(self) -> bool:
        return True

    def __bool__(self) -> bool:
        return True


class _Stage:
    def __init__(self, root: _Prim) -> None:
        self._root = root

    def GetPrimAtPath(self, _path: str) -> _Prim:
        return self._root


class _Physics:
    RigidBodyAPI = object()


def test_resolves_exporter_wrappers_to_native_rigid_links() -> None:
    root = _Prim("H1")
    root.add(_Prim("pelvis", rigid=True))
    root.add(_Prim("visual_mesh"))

    reader = IsaacVisualNodeReader(
        stage=_Stage(root),
        usd_geom=_Geom,
        usd_physics=_Physics,
        root_prim_path="/World/H1",
        visual_node_paths=[
            ["World"],
            ["World", "h1"],
            ["World", "h1", "pelvis"],
            ["World", "h1", "visual_mesh"],
        ],
    )

    assert reader.node_paths == (("World", "h1", "pelvis"),)
    pose = reader.read_pose(("World", "h1", "pelvis"))
    assert pose.position_m == (1.0, 2.0, 3.0)
    assert pose.orientation_quaternion_xyzw == (
        pytest.approx(0.0),
        pytest.approx(0.0),
        pytest.approx(0.7071068),
        pytest.approx(0.7071068),
    )


def test_reads_runtime_rigid_link_pose_relative_to_entity_root() -> None:
    root = _Prim("H1")
    root.add(_Prim("pelvis", rigid=True))
    reader = IsaacVisualNodeReader(
        stage=_Stage(root),
        usd_geom=_Geom,
        usd_physics=_Physics,
        root_prim_path="/World/H1",
        visual_node_paths=[["World", "h1", "pelvis"]],
        rigid_prim_type=_RuntimeRigid,
        read_root_pose=lambda: ([1.0, 1.0, 1.0], [0.0, 0.0, 0.0, 1.0]),
    )

    pose = reader.read_pose(("World", "h1", "pelvis"))

    assert pose.position_m == pytest.approx((0.0, 1.0, 2.0))
    assert pose.orientation_quaternion_xyzw == pytest.approx(
        (0.0, 0.0, 0.7071068, 0.7071068)
    )
