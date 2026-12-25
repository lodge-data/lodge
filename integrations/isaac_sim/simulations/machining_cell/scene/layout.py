"""Where everything stands, and how model state maps to what the scene shows. Pure Python.

World frame: meters, Z up, X to the right of the main machine row, machine fronts face -Y. All
numbers here are scene placement, not factory logic. State-to-look mappings are functions so they
can be unit-tested without Isaac.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import dims

# --- placements: asset file stem, origin (x, y), yaw about Z in degrees ---------------------------


@dataclass(frozen=True)
class Placement:
    asset: str
    x: float
    y: float
    rz: float = 0.0


MACHINES = {
    "SAW1": Placement("saw", -6.6, 0.55),
    "VMC1": Placement("vmc_5ax", -2.2, 1.05),
    "VMC2": Placement("vmc_3ax", 2.0, 1.05),
    "LATHE1": Placement("lathe", 5.8, 0.95),
    "CMM1": Placement("cmm", 10.8, 1.40),
}
BENCHES = {
    "DEBURR1": Placement("bench_deburr", 16.6, -2.0, -90.0),
    "PACK1": Placement("bench_pack", 16.6, -5.2, -90.0),
}
ROBOT_BASE_XY = (-2.2, -0.50)  # pedestal centre; UR10e mounts on top
PEDESTAL_HEIGHT = dims.PEDESTAL_HEIGHT

# Support furniture that holds totes. Key = location name the model uses.
SUPPORTS = {
    "RACK_RAW": Placement("rack_raw", -10.4, 2.2),
    "WIP:vmc": Placement("tray_table", -3.0, -0.50),
    "OUT:VMC1": Placement("tray_table", -1.4, -0.50),
    "OUT:SAW1": Placement("tray_table", -5.3, -0.85),
    "OUT:VMC2": Placement("tray_table", 3.4, -0.85),
    "WIP:lathe": Placement("cart", 4.1, -1.1, 90.0),
    "OUT:LATHE1": Placement("tray_table", 7.4, -0.85),
    "WIP:cmm": Placement("cart", 9.1, -0.6, 90.0),
    "OUT:CMM1": Placement("tray_table", 8.9, -1.7),
    "WIP:deburr": Placement("cart", 14.4, -1.6, 90.0),
    "WIP:pack": Placement("cart", 14.4, -5.0, 90.0),
    "SCRAP": Placement("scrap_bin", 13.0, -8.2),
    "SHIPPED": Placement("crate", 15.2, -8.2),
}
SCENE_ASSETS = sorted(
    {p.asset for p in (*MACHINES.values(), *BENCHES.values(), *SUPPORTS.values())} | {"pedestal"}
)

OPERATOR_SPOTS = {  # (x, y, heading degrees; 90 = facing +Y toward the machines)
    "SAW1": (-6.0, -0.55, 90.0),
    "VMC1": (-0.1, -0.9, 90.0),
    "VMC2": (2.0, -0.9, 90.0),
    "LATHE1": (5.4, -0.8, 90.0),
    "CMM1": (9.7, 1.4, 0.0),
    "DEBURR1": (15.5, -2.0, 0.0),
    "PACK1": (15.5, -5.2, 0.0),
}
OPERATOR_HOME = {"OP-A": (-0.5, -2.6, 90.0), "OP-B": (6.0, -2.6, 90.0), "OP-C": (2.5, -2.6, 90.0)}

# --- world transforms of things inside assets, used to place parts --------------------------------


def machine_world(machine_id: str, local: tuple[float, float, float]) -> tuple[float, float, float]:
    p = MACHINES[machine_id]
    c, s = math.cos(math.radians(p.rz)), math.sin(math.radians(p.rz))
    return (p.x + c * local[0] - s * local[1], p.y + s * local[0] + c * local[1], local[2])


def machine_slot_world(
    machine_id: str, slot_local: tuple[float, float, float]
) -> tuple[float, float, float]:
    return machine_world(machine_id, slot_local)


def bench_slot_world(
    bench_id: str, slot_local: tuple[float, float, float]
) -> tuple[float, float, float]:
    p = BENCHES[bench_id]
    x, y = _rotate(p, (slot_local[0], slot_local[1]))
    return (x, y, slot_local[2])


# --- slots: where parts rest at each location -------------------------------------------

Slot = tuple[float, float, float, float]  # x, y, z of the part's bottom centre, yaw degrees


def _rotate(p: Placement, local: tuple[float, float]) -> tuple[float, float]:
    c, s = math.cos(math.radians(p.rz)), math.sin(math.radians(p.rz))
    return (p.x + c * local[0] - s * local[1], p.y + s * local[0] + c * local[1])


def _tote_slots(p: Placement, centres: list[tuple[float, float, float]]) -> list[Slot]:
    out: list[Slot] = []
    for cx, cy, cz in centres:
        for ox, oy in dims.tote_part_offsets():
            x, y = _rotate(p, (cx + ox, cy + oy))
            out.append((x, y, cz, p.rz))
    return out


def location_slots(name: str) -> list[Slot]:
    """All slots at a staging, output, ship or scrap location, in fill order."""
    p = SUPPORTS[name]
    if p.asset == "rack_raw":
        centres = dims.rack_tote_centres(dims.RACK_RAW_SIZE, dims.RACK_RAW_LEVELS, 3)
    elif p.asset == "cart":
        centres = [(0.0, 0.0, z + 0.02) for z in dims.CART_SHELVES]
    elif p.asset == "tray_table":
        centres = [(0.0, 0.0, 0.77)]
    elif p.asset == "scrap_bin":
        centres = [(0.0, 0.0, 0.08)]
    elif p.asset == "crate":
        return [
            (*_rotate(p, (-0.40 + i * 0.16, -0.30 + j * 0.15)), 0.19, p.rz)
            for j in range(5)
            for i in range(6)
        ]
    else:
        raise KeyError(name)
    return _tote_slots(p, centres)


def bench_tote_slots(bench_id: str) -> list[Slot]:
    return _tote_slots(BENCHES[bench_id], [(-0.45, 0.0, 0.92)])


# --- what the scene shows for a machine state -------------------------------------------

DOOR_OPEN_REASONS = {
    "loading",
    "unloading",
    "changeover",
    "tool_change",
    "planned_maintenance",
    "breakdown",
    "ready",
}


def door_target(state: str, reason: str) -> float:
    """0 closed, 1 open. Closed only while cutting, and while idle with nothing to do."""
    if state == "RUN":
        return 0.0
    return 1.0 if reason in DOOR_OPEN_REASONS else 0.0


def stack_lamps(state: str, reason: str) -> dict[str, bool]:
    """Which stack-light lenses are lit. Green runs, amber waits, red is down, blue is setup."""
    if state == "RUN":
        return {"G": True, "A": False, "R": False, "B": False}
    if state == "DOWN":
        planned = reason == "planned_maintenance"
        return {"G": False, "A": False, "R": not planned, "B": planned}
    if state == "SETUP":
        return {"G": False, "A": False, "R": False, "B": True}
    waiting = reason in ("waiting_operator", "no_work")
    return {"G": False, "A": waiting, "R": False, "B": False}


def screen_kind(state: str, reason: str) -> str:
    if state == "RUN":
        return "run"
    if state == "DOWN":
        return "down"
    if state == "SETUP":
        return "setup"
    return "idle"


def work_light_on(state: str, reason: str) -> bool:
    return state in ("RUN", "SETUP") or reason in DOOR_OPEN_REASONS


# --- cameras -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Shot:
    name: str
    eye: tuple[float, float, float]
    target: tuple[float, float, float]
    focal_mm: float = 24.0


SHOTS = {
    "wide": Shot("wide", (5.0, -8.2, 2.4), (3.6, 1.0, 1.25), 22.0),
    "overview": Shot("overview", (12.8, -7.0, 4.0), (2.5, 0.2, 1.0), 22.0),
    "robot": Shot("robot", (-2.2, -4.2, 2.0), (-2.2, 0.4, 1.25), 30.0),
    "robot_close": Shot("robot_close", (-3.6, -2.4, 1.6), (-2.2, 0.2, 1.1), 32.0),
    "vmc2": Shot("vmc2", (4.9, -3.9, 1.8), (2.0, 0.5, 1.25), 28.0),
    "lathe": Shot("lathe", (8.2, -4.0, 1.8), (5.8, 0.4, 1.3), 28.0),
    "cmm": Shot("cmm", (12.2, -3.6, 1.7), (10.8, 1.3, 1.0), 26.0),
    "benches": Shot("benches", (11.8, -4.2, 2.1), (16.6, -3.6, 1.0), 24.0),
    "trays": Shot("trays", (-3.0, -1.7, 1.45), (-3.0, -0.5, 0.8), 30.0),
    "vmc1_in": Shot("vmc1_in", (-2.2, -1.6, 1.5), (-2.2, 0.6, 1.0), 30.0),
}
