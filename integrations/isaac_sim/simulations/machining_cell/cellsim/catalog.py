"""Static plant data: machines, part families with routings, shifts.

Every number here is an engineering assumption for a mid-size job shop, not a measurement of a
real plant. Phase 2 replaces them with values calibrated from the shop's own machine data.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

# Simulation time zero is Monday 06:00 plant time. The plant clock is UTC in this model.
EPOCH = datetime(2026, 3, 2, 6, 0, 0, tzinfo=timezone.utc)
SECONDS_PER_DAY = 86400
EPOCH_SECONDS_OF_DAY = 6 * 3600

ENTERPRISE = "larkspur-precision"
SITE = "plant1"
AREA = "cell1"


@dataclass(frozen=True)
class MachineSpec:
    id: str
    resource_class: str  # saw | vmc | lathe | deburr | cmm | pack
    label: str
    speed_factor: float = 1.0  # multiplies cycle time (older machine > 1)
    cobot: bool = False  # a robot loads and unloads, so no operator for handling
    mtbf_run_s: float = 0.0  # mean run seconds between breakdowns, 0 means never
    mttr_median_s: float = 0.0
    tool_life_s: float = 0.0  # cutting seconds per tool, 0 means no wear model
    tool_change_s: float = 0.0
    tool_change_needs_operator: bool = True
    attended_run: bool = False  # operator is held for the whole cycle (deburr, pack)
    spindle_rpm: float = 0.0
    power_kw: float = 0.0


MACHINES: tuple[MachineSpec, ...] = (
    MachineSpec(
        "SAW1",
        "saw",
        "Horizontal band saw",
        mtbf_run_s=150 * 3600,
        mttr_median_s=2400,
        tool_life_s=20 * 3600,
        tool_change_s=900,
        power_kw=7.5,
    ),
    MachineSpec(
        "VMC1",
        "vmc",
        "5-axis vertical machining center",
        speed_factor=1.0,
        cobot=True,
        mtbf_run_s=55 * 3600,
        mttr_median_s=5400,
        tool_life_s=3 * 3600,
        tool_change_s=240,
        tool_change_needs_operator=False,
        spindle_rpm=12000.0,
        power_kw=22.0,
    ),
    MachineSpec(
        "VMC2",
        "vmc",
        "Vertical machining center",
        speed_factor=1.12,
        mtbf_run_s=45 * 3600,
        mttr_median_s=6300,
        tool_life_s=3 * 3600,
        tool_change_s=420,
        spindle_rpm=8000.0,
        power_kw=18.0,
    ),
    MachineSpec(
        "LATHE1",
        "lathe",
        "CNC turning center",
        mtbf_run_s=40 * 3600,
        mttr_median_s=4800,
        tool_life_s=2.5 * 3600,
        tool_change_s=360,
        spindle_rpm=3500.0,
        power_kw=15.0,
    ),
    MachineSpec("DEBURR1", "deburr", "Deburr bench", attended_run=True, power_kw=0.5),
    MachineSpec(
        "CMM1",
        "cmm",
        "Coordinate measuring machine",
        mtbf_run_s=300 * 3600,
        mttr_median_s=7200,
        power_kw=1.2,
    ),
    MachineSpec("PACK1", "pack", "Pack and ship bench", attended_run=True, power_kw=0.3),
)
MACHINE_BY_ID = {m.id: m for m in MACHINES}
MACHINING_CLASSES = ("vmc", "lathe")


@dataclass(frozen=True)
class OpSpec:
    name: str
    resource_class: str
    cycle_s: float  # per part at speed_factor 1
    setup_s: float  # changeover when the machine last ran a different setup
    load_s: float = 45.0
    unload_s: float = 30.0
    load_pct: float = 0.0  # mean spindle load while cutting


@dataclass(frozen=True)
class FamilySpec:
    key: str
    label: str
    ops: tuple[OpSpec, ...]
    batch_size: int  # parts per transfer batch between operations
    cmm_fail_base: float  # probability a part fails inspection with a fresh tool
    rework_share: float  # share of failures that can be reworked rather than scrapped
    color: tuple[float, float, float]  # blank colour in the scene
    feature: str = ""  # the dimension the CMM program measures
    nominal_mm: float = 0.0
    tol_mm: float = 0.0

    def last_machining_index(self) -> int:
        return max(i for i, o in enumerate(self.ops) if o.resource_class in MACHINING_CLASSES)


def _op(name: str, cls: str, cycle: float, setup: float, **kw: float) -> OpSpec:
    return OpSpec(name, cls, cycle, setup, **kw)


_CMM = {"load_s": 60.0, "unload_s": 30.0}

FAMILIES: dict[str, FamilySpec] = {
    "manifold": FamilySpec(
        "manifold",
        "Hydraulic manifold block",
        (
            _op("saw_cut", "saw", 240, 300, load_pct=35),
            _op("mill_5ax", "vmc", 1500, 2700, load_pct=72),
            _op("deburr", "deburr", 300, 0),
            _op("cmm_inspect", "cmm", 480, 420, **_CMM),
            _op("pack", "pack", 60, 0),
        ),
        batch_size=4,
        cmm_fail_base=0.04,
        rework_share=0.6,
        color=(0.55, 0.57, 0.60),
        feature="port_bore_dia",
        nominal_mm=12.700,
        tol_mm=0.025,
    ),
    "bracket": FamilySpec(
        "bracket",
        "Mounting bracket",
        (
            _op("saw_cut", "saw", 120, 300, load_pct=30),
            _op("mill_5ax", "vmc", 540, 1800, load_pct=64),
            _op("deburr", "deburr", 150, 0),
            _op("cmm_inspect", "cmm", 240, 420, **_CMM),
            _op("pack", "pack", 40, 0),
        ),
        batch_size=6,
        cmm_fail_base=0.03,
        rework_share=0.5,
        color=(0.76, 0.52, 0.22),
        feature="hole_pattern_pos",
        nominal_mm=0.0,
        tol_mm=0.050,
    ),
    "shaft": FamilySpec(
        "shaft",
        "Turned shaft",
        (
            _op("saw_cut", "saw", 90, 300, load_pct=30),
            _op("turn", "lathe", 420, 1500, load_pct=68),
            _op("deburr", "deburr", 90, 0),
            _op("cmm_inspect", "cmm", 300, 420, **_CMM),
            _op("pack", "pack", 40, 0),
        ),
        batch_size=6,
        cmm_fail_base=0.035,
        rework_share=0.5,
        color=(0.48, 0.52, 0.58),
        feature="journal_dia",
        nominal_mm=25.400,
        tol_mm=0.013,
    ),
    "valve_body": FamilySpec(
        "valve_body",
        "Valve body",
        (
            _op("saw_cut", "saw", 180, 300, load_pct=35),
            _op("turn", "lathe", 600, 1500, load_pct=70),
            _op("mill_5ax", "vmc", 900, 2100, load_pct=74),
            _op("deburr", "deburr", 360, 0),
            _op("cmm_inspect", "cmm", 600, 420, **_CMM),
            _op("pack", "pack", 60, 0),
        ),
        batch_size=3,
        cmm_fail_base=0.06,
        rework_share=0.6,
        color=(0.62, 0.30, 0.20),
        feature="spool_bore_dia",
        nominal_mm=19.050,
        tol_mm=0.010,
    ),
}

# A finish pass is a short return to the last machining operation after a rework inspection.
REWORK_CYCLE_FRACTION = 0.35
CMM_WEAR_FAIL_GAIN = 0.30  # added failure probability at a fully worn tool (squared in wear)


@dataclass(frozen=True)
class OperatorSpec:
    id: str
    shift: str


OPERATORS: tuple[OperatorSpec, ...] = (
    OperatorSpec("OP-A", "day"),
    OperatorSpec("OP-B", "day"),
    OperatorSpec("OP-C", "evening"),
)
# (start hour, end hour) in plant time. Nights and weekends are unstaffed (lights-out for cobot).
SHIFT_HOURS = {"day": (6.0, 14.5), "evening": (14.5, 23.0)}
