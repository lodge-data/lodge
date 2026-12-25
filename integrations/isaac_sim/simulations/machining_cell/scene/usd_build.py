"""Assemble the stage: room, lights, machines, furniture, robot mount, cameras. Isaac only.

Machines and furniture are Blender USDs under <assets>/usd/<name>_isaac.usd. Their moving parts are
wrapped in `Rig`s; their stack-light lenses, screens and work lights are found by name so the
applier can change them with machine state.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from pxr import Gf, Usd, UsdGeom, UsdLux

from scene import environment, layout
from scene.usd_util import (
    Rig,
    SimpleMaterial,
    add_sphere_light,
    find_prim,
    has_prim,
)

PLANT_TWIN = Path(__file__).resolve().parents[4] / "landing" / "tools" / "plant-twin"
sys.path.insert(0, str(PLANT_TWIN))

RIGS = {
    "vmc_5ax": ("Door_L", "Door_R", "Head", "Table"),
    "vmc_3ax": ("Door_L", "Door_R", "Head", "Table"),
    "lathe": ("Door_L", "Door_R", "Chuck", "Carriage", "Turret"),
    "cmm": ("Bridge", "Carriage", "Quill"),
    "saw": ("SawHead",),
}
LAMP_COLORS = {
    "G": (0.12, 0.95, 0.25),
    "A": (1.0, 0.55, 0.05),
    "R": (1.0, 0.06, 0.04),
    "B": (0.1, 0.35, 1.0),
}
SCREEN_COLORS = {
    "run": (0.1, 0.85, 0.35),
    "idle": (0.12, 0.35, 0.8),
    "down": (0.9, 0.1, 0.08),
    "setup": (0.95, 0.6, 0.1),
    "pass": (0.1, 0.95, 0.3),
    "fail": (1.0, 0.1, 0.08),
    "off": (0.03, 0.04, 0.05),
}
WORK_LIGHT = 80000.0  # small bright lamps (nits) inside each machine
WORK_LOW = 45000.0
LAMP_EMISSIVE = 2500.0
SCREEN_EMISSIVE = 260.0


@dataclass
class MachineHandle:
    id: str
    asset: str
    root: Usd.Prim
    rigs: dict[str, Rig]
    lamps: dict[str, Usd.Prim]
    screen: Usd.Prim | None
    light: UsdLux.SphereLight | None
    light2: UsdLux.SphereLight | None
    sidecar: dict
    lamp_state: tuple | None = None
    screen_state: str | None = None
    light_state: bool | None = None


@dataclass
class Handles:
    stage: Usd.Stage
    kit: object
    assets: Path
    machines: dict[str, MachineHandle] = field(default_factory=dict)
    lamp_mats: dict[tuple[str, bool], object] = field(default_factory=dict)
    screen_mats: dict[str, object] = field(default_factory=dict)
    people: dict[str, Usd.Prim] = field(default_factory=dict)
    cameras: dict[str, Usd.Prim] = field(default_factory=dict)
    robot: object = None
    light_scale: float = 1.0
    stage_cache: dict = field(default_factory=dict)


def asset_url(assets: Path, name: str) -> str:
    path = assets / "usd" / f"{name}_isaac.usd"
    if not path.exists():
        raise FileNotFoundError(f"missing asset {path}: run blender/build_all.sh first")
    return str(path)


def make_state_materials(h: Handles) -> None:
    kit = h.kit
    for key, color in LAMP_COLORS.items():
        h.lamp_mats[(key, True)] = kit.omnipbr(
            f"LampOn_{key}", color, emissive=color, emissive_intensity=LAMP_EMISSIVE
        )
    for key, color in SCREEN_COLORS.items():
        dim = tuple(c * 0.4 for c in color)
        h.screen_mats[key] = kit.omnipbr(
            f"Screen_{key}", dim, emissive=color, emissive_intensity=SCREEN_EMISSIVE
        )


def place_asset(h: Handles, path: str, name: str, x: float, y: float, rz: float) -> Usd.Prim:
    h.kit.ref(path, asset_url(h.assets, name), (x, y, 0.0), rz)
    return h.stage.GetPrimAtPath(path)


def safety_glass(h: Handles):
    """Window glass: nearly clear, rough enough that the roof lights only haze it, so the spindle
    and the part behind it stay visible. (OmniGlass and a low-roughness preview surface both
    rendered the window as a black mirror in RTX real-time.)"""
    stand_in = SimpleMaterial(
        h.stage, "/World/Looks/SafetyGlass", (0.9, 0.95, 0.97), rough=0.4, opacity=0.10, ior=1.02
    )
    return stand_in.bind


def add_machine(h: Handles, mid: str, pl: layout.Placement) -> MachineHandle:
    root = place_asset(h, f"/World/Machines/{mid}", pl.asset, pl.x, pl.y, pl.rz)
    sidecar = json.loads((h.assets / "usd" / f"{pl.asset}.json").read_text())
    rigs = {name: Rig(find_prim(root, name)) for name in RIGS[pl.asset]}
    lamps = {k: find_prim(root, f"Lamp_{k}") for k in "GARB"}
    screen = find_prim(root, "Screen") if has_prim(root, "Screen") else None
    bind_glass = (
        safety_glass(h)
        if "/World/Looks/SafetyGlass" not in h.stage_cache
        else h.stage_cache["/World/Looks/SafetyGlass"]
    )
    h.stage_cache["/World/Looks/SafetyGlass"] = bind_glass
    for prim in Usd.PrimRange(root):
        if prim.GetName().endswith("_Glass") and prim.GetTypeName() == "Mesh":
            bind_glass(prim)
    wl = sidecar["work_light"]
    wx, wy, wz = layout.machine_world(mid, tuple(wl))
    light = add_sphere_light(
        h.stage, f"/World/Lights/Work_{mid}", (wx, wy, wz), 0.03, WORK_LIGHT * h.light_scale
    )
    light2 = add_sphere_light(
        h.stage,
        f"/World/Lights/WorkLow_{mid}",
        (wx, wy - 0.35, wz - 0.65),
        0.03,
        WORK_LOW * h.light_scale,
    )
    handle = MachineHandle(mid, pl.asset, root, rigs, lamps, screen, light, light2, sidecar)
    h.machines[mid] = handle
    return handle


def add_furniture(h: Handles) -> None:
    UsdGeom.Xform.Define(h.stage, "/World/Furniture")
    for name, pl in layout.SUPPORTS.items():
        place_asset(h, f"/World/Furniture/{name.replace(':', '_')}", pl.asset, pl.x, pl.y, pl.rz)
    for name, pl in layout.BENCHES.items():
        place_asset(h, f"/World/Furniture/{name}", pl.asset, pl.x, pl.y, pl.rz)
    place_asset(h, "/World/Furniture/pedestal", "pedestal", *layout.ROBOT_BASE_XY, 90.0)


def add_cameras(h: Handles) -> None:
    UsdGeom.Xform.Define(h.stage, "/World/Cameras")
    cam = UsdGeom.Camera.Define(h.stage, "/World/Cameras/Live")
    cam.CreateHorizontalApertureAttr(36.0)
    cam.CreateClippingRangeAttr(Gf.Vec2f(0.05, 500.0))
    cam.AddTransformOp()
    h.cameras["Live"] = cam.GetPrim()


def build_stage(stage: Usd.Stage, kit, assets: Path, light_scale: float = 1.0) -> Handles:
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(stage.GetPrimAtPath("/World"))
    h = Handles(stage, kit, assets, light_scale=light_scale)
    environment.build_environment(h, assets)
    make_state_materials(h)
    UsdGeom.Xform.Define(stage, "/World/Machines")
    for mid, pl in layout.MACHINES.items():
        add_machine(h, mid, pl)
    add_furniture(h)
    add_cameras(h)
    return h
