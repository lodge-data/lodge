"""Synthetic stand-ins for the Blender assets, the UR10e and Isaac's StageKit, for tests that run
the scene code against real pxr (usd-core) without Isaac Sim."""

from __future__ import annotations

import json
import math
import sys
import types
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade

import dims
from scene import layout
from scene.usd_util import SimpleMaterial

MACHINE_PIVOTS = {
    "vmc_5ax": ("Door_L", "Door_R", "Head", "Table"),
    "vmc_3ax": ("Door_L", "Door_R", "Head", "Table"),
    "lathe": ("Door_L", "Door_R", "Chuck", "Carriage", "Turret"),
    "cmm": ("Bridge", "Carriage", "Quill"),
    "saw": ("SawHead",),
}
SIDECARS = {
    "vmc_5ax": dict(
        door_travel=0.56,
        head_travel=0.30,
        table_motion="rotate_c",
        work_light=[0, dims.VMC_TABLE_Y, 2.05],
    ),
    "vmc_3ax": dict(
        door_travel=0.56,
        head_travel=0.30,
        table_motion="slide_x",
        work_light=[0, dims.VMC_TABLE_Y, 2.05],
    ),
    "lathe": dict(door_travel=0.70, carriage_travel=0.45, work_light=[0, -0.1, 1.85]),
    "cmm": dict(work_light=[0, 0, 2.2]),
    "saw": dict(head_drop_deg=18.0, work_light=[0, 0, 1.4]),
}
LINKS = (
    "base_link",
    "shoulder_link",
    "upper_arm_link",
    "forearm_link",
    "wrist_1_link",
    "wrist_2_link",
    "wrist_3_link",
)
JOINTS = (
    "shoulder_pan_joint",
    "shoulder_lift_joint",
    "elbow_joint",
    "wrist_1_joint",
    "wrist_2_joint",
    "wrist_3_joint",
)
# UR10e joint origins in the parent link frame: (xyz, rpy). Every joint turns about its own Z.
UR_ORIGINS = (
    ((0, 0, 0.1807), (0, 0, 0)),
    ((0, 0, 0), (math.pi / 2, 0, 0)),
    ((-0.6127, 0, 0), (0, 0, 0)),
    ((-0.57155, 0, 0.17415), (0, 0, 0)),
    ((0, -0.11985, 0), (math.pi / 2, 0, 0)),
    ((0, 0.11655, 0), (math.pi / 2, math.pi, math.pi)),
)


def quat_from_rpy(r: float, p: float, y: float) -> Gf.Quatd:
    # URDF rpy is Rz(y) Ry(p) Rx(r) on column vectors; Gf composes left to right
    rot = (
        Gf.Rotation(Gf.Vec3d(1, 0, 0), math.degrees(r))
        * Gf.Rotation(Gf.Vec3d(0, 1, 0), math.degrees(p))
        * Gf.Rotation(Gf.Vec3d(0, 0, 1), math.degrees(y))
    )
    return rot.GetQuat()


def _mesh_cube(stage: Usd.Stage, path: str) -> None:
    UsdGeom.Cube.Define(stage, path).CreateSizeAttr(0.05)


def write_machine(path: Path, name: str) -> None:
    stage = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    root = UsdGeom.Xform.Define(stage, f"/{name}")
    stage.SetDefaultPrim(root.GetPrim())
    for pivot in MACHINE_PIVOTS[name]:
        x = UsdGeom.Xform.Define(stage, f"/{name}/{pivot}")
        x.AddTransformOp().Set(Gf.Matrix4d(1))
    for lens in "GARB":
        _mesh_cube(stage, f"/{name}/Lamp_{lens}")
    _mesh_cube(stage, f"/{name}/Screen")
    stage.GetRootLayer().Save()


def write_plain(path: Path, name: str) -> None:
    stage = Usd.Stage.CreateNew(str(path))
    root = UsdGeom.Xform.Define(stage, f"/{name}")
    stage.SetDefaultPrim(root.GetPrim())
    _mesh_cube(stage, f"/{name}/Body")
    stage.GetRootLayer().Save()


def write_ur(path: Path) -> None:
    """A six-joint arm with the UR10e's kinematics, links authored at q = 0."""
    stage = Usd.Stage.CreateNew(str(path))
    root = UsdGeom.Xform.Define(stage, "/Robot")
    stage.SetDefaultPrim(root.GetPrim())
    world = Gf.Matrix4d(1)
    frames = [world]
    for xyz, rpy in UR_ORIGINS:
        rot = Gf.Matrix4d().SetRotate(quat_from_rpy(*rpy))
        world = rot * Gf.Matrix4d().SetTranslate(Gf.Vec3d(*xyz)) * world
        frames.append(world)
    for link, frame in zip(LINKS, frames):
        x = UsdGeom.Xform.Define(stage, f"/Robot/{link}")
        x.AddTransformOp().Set(frame)
    UsdGeom.Xform.Define(stage, "/Robot/joints")
    for i, (joint, (xyz, rpy)) in enumerate(zip(JOINTS, UR_ORIGINS)):
        j = UsdPhysics.RevoluteJoint.Define(stage, f"/Robot/joints/{joint}")
        j.CreateBody0Rel().SetTargets([Sdf.Path(f"/Robot/{LINKS[i]}")])
        j.CreateBody1Rel().SetTargets([Sdf.Path(f"/Robot/{LINKS[i + 1]}")])
        j.CreateAxisAttr("Z")
        j.CreateLocalPos0Attr().Set(Gf.Vec3f(*xyz))
        j.CreateLocalRot0Attr().Set(Gf.Quatf(quat_from_rpy(*rpy)))
        j.CreateLocalPos1Attr().Set(Gf.Vec3f(0, 0, 0))
        j.CreateLocalRot1Attr().Set(Gf.Quatf(1, 0, 0, 0))
        j.CreateLowerLimitAttr().Set(-360.0)
        j.CreateUpperLimitAttr().Set(360.0)
    stage.GetRootLayer().Save()


def write_assets(root: Path) -> Path:
    usd = root / "usd"
    usd.mkdir(parents=True)
    for name in MACHINE_PIVOTS:
        write_machine(usd / f"{name}_isaac.usd", name)
        (usd / f"{name}.json").write_text(json.dumps(SIDECARS[name]))
    plain = {p.asset for p in (*layout.SUPPORTS.values(), *layout.BENCHES.values())} | {"pedestal"}
    for name in plain:
        write_plain(usd / f"{name}_isaac.usd", name)
    for family in dims.PART_SIZE:
        for variant in ("blank", "machined"):
            write_plain(usd / f"part_{family}_{variant}_isaac.usd", f"part_{family}_{variant}")
    write_ur(usd / "ur10e.usd")
    return root


class FakeKit:
    """The slice of plant-twin's StageKit the scene code uses."""

    def __init__(self, stage: Usd.Stage):
        self.stage = stage
        UsdGeom.Xform.Define(stage, "/World/Looks")

    def ref(self, path, url, t=(0, 0, 0), rz=0.0, scale=None):
        x = UsdGeom.Xform.Define(self.stage, path)
        x.AddTranslateOp().Set(Gf.Vec3d(*t))
        x.AddRotateZOp().Set(float(rz))
        x.GetPrim().GetReferences().AddReference(url)
        return x

    def omnipbr(
        self, name, color, metallic=0.0, roughness=0.5, emissive=None, emissive_intensity=0.0
    ):
        return SimpleMaterial(
            self.stage, f"/World/Looks/{name}", color, roughness, metallic, emissive
        ).mat

    def bind(self, prim, mat):
        UsdShade.MaterialBindingAPI.Apply(prim).Bind(mat, UsdShade.Tokens.strongerThanDescendants)


def stub_omni_client() -> None:
    """scene.robot imports omni.client for asset lookup; tests resolve the arm themselves."""
    omni = sys.modules.setdefault("omni", types.ModuleType("omni"))
    client = types.ModuleType("omni.client")
    client.Result = types.SimpleNamespace(OK=0)
    client.stat = lambda url: (0, None)
    sys.modules["omni.client"] = client
    omni.client = client
    sys.modules.setdefault(
        "common",
        types.SimpleNamespace(ROOT="/nowhere", SIMREADY="/nowhere/s", DTWIN="/nowhere/d"),
    )
