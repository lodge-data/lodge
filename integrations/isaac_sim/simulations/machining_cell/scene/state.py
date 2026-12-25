"""What the scene shows, derived only from the factory event stream. Pure Python, no Isaac.

`SceneModel.apply(event)` records what the plant just reported. `SceneModel.frame(sim_now, dt,
robot)` returns the pose of every visual thing for one rendered frame. Nothing here invents a
machine state: doors, lamps, screens, parts, the robot and the operators all follow events.

Two clocks: robot motion and doors follow SIMULATED time (so they stay in step with the model at any
speed), cosmetic spindle, table and probe motion and operator walking follow VIDEO time.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

import dims
from scene import layout
from scene.slots import SlotBook

MACHINING_OPS = {"mill_5ax", "turn"}
COBOT_MACHINE = "VMC1"
DOOR_SIM_S = 4.0  # simulated seconds for a door to travel fully
WALK_SPEED = 1.3  # m/s, video time
HOP_VIDEO_S = 1.3
POP_VIDEO_S = 0.5
FLASH_VIDEO_S = 4.0
HOP_MAX_DISTANCE = 2.6
SCREEN_FLASH = {"PASS": "pass", "FAIL": "fail"}

# A part inside a machine: bottom-centre pose for each machine (family size supplied by caller).
MACHINE_PART_YAW = {"SAW1": 90.0}


class RobotKinematics(Protocol):
    def pose(self, job: CobotJob, p: float) -> RobotPose: ...


@dataclass
class RobotPose:
    q: list[float] | None
    tcp: tuple[float, float, float]
    gripper: float  # 0 open .. 1 closed on a part
    holding: bool


@dataclass
class CobotJob:
    unit: str
    kind: str  # load | unload
    start_s: float
    duration_s: float
    src: layout.Slot
    dst: layout.Slot
    machine: str
    half_height: float = 0.03  # half the part height: the gripper holds it mid-height
    half_width: float = 0.06  # half the part size between the gripper jaws
    plan: object | None = None  # robot trajectory, filled in when the job is planned
    done: bool = False

    def progress(self, sim_now: float) -> float:
        return max(0.0, min(1.0, (sim_now - self.start_s) / max(self.duration_s, 1e-6)))


@dataclass
class Transfer:
    unit: str
    mode: str  # hop | pop
    start_video: float
    duration: float
    src: layout.Slot
    dst: layout.Slot


@dataclass
class UnitVisual:
    id: str
    wo: str = ""
    family: str = "bracket"
    machined: bool = False
    location: str = "SUPPLIER"
    pose: layout.Slot | None = None  # resting pose when not in motion
    hidden: bool = False  # location full, or not yet delivered


@dataclass
class MachineLook:
    state: str = "IDLE"
    reason: str = "no_work"
    door: float = 0.0
    door_target: float = 0.0
    spindle: float = 0.0
    active: float = 0.0  # 0..1 smoothed "cutting" amount
    phase: float = 0.0
    table_deg: float = 0.0
    flash: tuple[str, float] | None = None
    cycle_start_s: float = 0.0
    cycle_s: float = 0.0
    last_sim: float = 0.0
    since: float = 0.0  # simulated time of the last state change


@dataclass
class OperatorVisual:
    id: str
    x: float
    y: float
    heading: float
    path: list[tuple[float, float]] = field(default_factory=list)
    target_heading: float = 90.0
    mode: str = "idle"  # idle | walk | work
    machine: str | None = None
    visible: bool = False


@dataclass
class FrameState:
    sim_now: float
    machines: dict[str, MachineLook]
    machine_motion: dict[str, dict[str, float]]
    # pose, scale, visible, family, machined, location
    units: dict[str, tuple[layout.Slot, float, bool, str, bool, str]]
    operators: dict[str, OperatorVisual]
    robot: RobotPose | None


class SceneModel:
    def __init__(self, slots: SlotBook | None = None):
        self.slots = slots or SlotBook()
        self.machines = {m: MachineLook() for m in (*layout.MACHINES, *layout.BENCHES)}
        self.units: dict[str, UnitVisual] = {}
        self.transfers: dict[str, Transfer] = {}
        self.jobs: dict[str, CobotJob] = {}
        self.operators = {
            o: OperatorVisual(o, *layout.OPERATOR_HOME[o]) for o in layout.OPERATOR_HOME
        }
        self.on_shift: set[str] = set()
        self.video_t = 0.0
        self.counts: dict[str, int] = {}
        self.last_robot: RobotPose | None = None
        self.on_job: Callable[[CobotJob], None] | None = None  # plans the robot move at job start

    # ------------------------------------------------------------------ events

    def apply(self, ev: Any) -> None:
        handler = getattr(self, f"_on_{ev.kind}", None)
        if handler:
            handler(ev)

    def _unit(self, unit_id: str, wo: str = "", family: str | None = None) -> UnitVisual:
        u = self.units.get(unit_id)
        if u is None:
            u = self.units[unit_id] = UnitVisual(unit_id, wo)
        if family:
            u.family = family
        return u

    def _on_machine_state(self, ev: Any) -> None:
        look = self.machines.get(ev.device)
        if look is None:
            return
        state, reason = ev.data["state"], ev.data["reason"]
        look.state, look.reason, look.since = state, reason, ev.t
        look.door_target = layout.door_target(state, reason)
        unit = ev.data.get("unit")
        if unit and reason in ("loading", "unloading") and ev.device != COBOT_MACHINE:
            dest = ev.device if reason == "loading" else f"OUT:{ev.device}"
            self._relocate(self._unit(unit), dest)

    def _on_telemetry(self, ev: Any) -> None:
        look = self.machines.get(ev.device)
        if look is not None:
            look.spindle = (ev.data.get("spindle_load_pct") or 0.0) / 100.0

    def _on_cycle_started(self, ev: Any) -> None:
        look = self.machines.get(ev.device)
        if look is not None:
            look.cycle_start_s, look.cycle_s = ev.t, ev.data["cycle_s"]
        if ev.device in layout.BENCHES:
            self._relocate(self._unit(ev.data["unit"]), ev.device)

    def _on_cycle_completed(self, ev: Any) -> None:
        if ev.data["op"] in MACHINING_OPS:
            self._unit(ev.data["unit"]).machined = True

    def _on_inspection_result(self, ev: Any) -> None:
        look = self.machines.get(ev.device)
        if look is not None:
            look.flash = (SCREEN_FLASH[ev.data["result"]], self.video_t + FLASH_VIDEO_S)

    def _on_operator_assigned(self, ev: Any) -> None:
        op = self.operators.get(ev.data["operator"])
        spot = layout.OPERATOR_SPOTS.get(ev.device)
        if op is None or spot is None:
            return
        op.machine = ev.device
        if (op.x, op.y) != spot[:2]:
            op.path = layout_route((op.x, op.y), spot[:2])
        op.target_heading = spot[2]
        op.mode = "walk" if op.path else "work"

    def _on_operator_released(self, ev: Any) -> None:
        op = self.operators.get(ev.data["operator"])
        if op is not None and not op.path:
            op.mode = "idle"

    def _on_part_moved(self, ev: Any) -> None:
        d = ev.data
        unit = self._unit(d["unit"], d["wo"], d["family"])
        job = self.jobs.get(unit.id)
        if job is not None and not job.done:
            job.done = True
            self._place(unit, d["to"])
            return
        self._relocate(unit, d["to"])

    def _on_cobot_action(self, ev: Any) -> None:
        d = ev.data
        unit = self._unit(d["unit"])
        if d["action"] == "load":
            src = unit.pose or self.slots.slots["WIP:vmc"][0]  # a full tray hides parts, not jobs
            dst = self._machine_slot(d["machine"], unit)
        else:
            src = unit.pose or self._machine_slot(d["machine"], unit)
            out = f"OUT:{d['machine']}"
            dst = self.slots.take(out, unit.id) if self.slots.knows(out) else None
            dst = dst or self._machine_slot(d["machine"], unit)
        unit.hidden = False
        unit.pose = src
        self.transfers.pop(unit.id, None)
        job = CobotJob(
            unit.id,
            d["action"],
            ev.t,
            d["duration_s"],
            src,
            dst,
            d["machine"],
            dims.PART_SIZE[unit.family][2] / 2,
            dims.PART_SIZE[unit.family][0] / 2,
        )
        self.jobs[unit.id] = job
        if self.on_job is not None:
            self.on_job(job)

    # ------------------------------------------------------------------ placing parts

    def _machine_slot(self, device: str, unit: UnitVisual) -> layout.Slot:
        size = dims.PART_SIZE[unit.family]
        if device in layout.MACHINES:
            pl = layout.MACHINES[device]
            if pl.asset.startswith("vmc"):
                x, y, z = layout.machine_world(device, (0.0, dims.VMC_TABLE_Y, dims.VMC_TABLE_Z))
                return (x, y, z, MACHINE_PART_YAW.get(device, 0.0))
            if pl.asset == "lathe":
                ax = layout.machine_world(device, (-0.38 + size[0] / 2 - 0.02, -0.10, 1.30))
                return (ax[0], ax[1], ax[2] - size[2] / 2, 0.0)
            if pl.asset == "cmm":
                x, y, z = layout.machine_world(device, (0.0, 0.0, dims.CMM_TABLE_Z + 0.03))
                return (x, y, z, 0.0)
            if pl.asset == "saw":
                x, y, z = layout.machine_world(device, (0.0, -0.05, dims.SAW_VISE_Z - 0.08))
                return (x, y, z, 90.0)
        bench = layout.BENCHES[device]
        slot = {"DEBURR1": (0.18, -0.12, 0.90), "PACK1": (0.45, -0.19, 0.95)}[device]
        x, y, z = layout.bench_slot_world(device, slot)
        return (x, y, z, bench.rz)

    def _target_pose(self, unit: UnitVisual, location: str) -> layout.Slot | None:
        if location in layout.MACHINES or location in layout.BENCHES:
            self.slots.release(unit.id)
            return self._machine_slot(location, unit)
        if self.slots.knows(location):
            return self.slots.take(location, unit.id)
        self.slots.release(unit.id)
        return None  # SUPPLIER, STOCK: not in the scene

    def _place(self, unit: UnitVisual, location: str) -> None:
        unit.location = location
        pose = self._target_pose(unit, location)
        unit.pose, unit.hidden = pose, pose is None
        self.counts[location] = self._count_at(location)

    def _count_at(self, location: str) -> int:
        return sum(1 for u in self.units.values() if u.location == location)

    def _relocate(self, unit: UnitVisual, location: str) -> None:
        """Move a part by hand: a short hop when the places are close, otherwise a pop."""
        if unit.location == location or unit.id in self.jobs and not self.jobs[unit.id].done:
            return
        src = unit.pose
        old = unit.location
        self._place(unit, location)
        self.counts[old] = self._count_at(old)
        if src is None or unit.pose is None:
            return
        dist = math.hypot(src[0] - unit.pose[0], src[1] - unit.pose[1])
        mode = "hop" if dist <= HOP_MAX_DISTANCE else "pop"
        self.transfers[unit.id] = Transfer(
            unit.id,
            mode,
            self.video_t,
            HOP_VIDEO_S if mode == "hop" else POP_VIDEO_S,
            src,
            unit.pose,
        )

    # ------------------------------------------------------------------ frame

    def settle(self) -> None:
        """Jump to the picture the events so far imply: doors at rest, parts landed, people at
        their stations. Used after a pre-roll that ran the plant without rendering it."""
        for look in self.machines.values():
            look.door, look.flash = look.door_target, None
        self.transfers.clear()
        for op in self.operators.values():
            spot = layout.OPERATOR_SPOTS.get(op.machine) if op.machine else None
            if spot is not None:
                op.x, op.y, op.heading, op.path = spot[0], spot[1], spot[2], []
                op.mode = "work" if op.mode in ("walk", "work") else "idle"
        self.video_t = 0.0

    def set_on_shift(self, operators: list[str]) -> None:
        self.on_shift = set(operators)

    def frame(self, sim_now: float, dt: float, robot: RobotKinematics | None) -> FrameState:
        self.video_t += dt
        motion = {
            mid: self._advance_machine(mid, look, sim_now, dt)
            for mid, look in self.machines.items()
        }
        self._advance_operators(dt)
        units, robot_pose = self._unit_poses(sim_now, robot)
        self.last_robot = robot_pose or self.last_robot
        looks = {mid: replace(look) for mid, look in self.machines.items()}
        people = {oid: replace(op, path=list(op.path)) for oid, op in self.operators.items()}
        return FrameState(sim_now, looks, motion, units, people, robot_pose)

    def _advance_machine(
        self, mid: str, look: MachineLook, sim_now: float, dt: float
    ) -> dict[str, float]:
        sim_dt = max(sim_now - look.last_sim, 0.0)  # doors travel in simulated seconds
        look.last_sim = sim_now
        delta = sim_dt / DOOR_SIM_S
        if look.door < look.door_target:
            look.door = min(look.door_target, look.door + delta)
        elif look.door > look.door_target:
            look.door = max(look.door_target, look.door - delta)
        running = look.state == "RUN"
        look.active += ((1.0 if running else 0.0) - look.active) * min(1.0, dt * 3.0)
        look.phase += dt * (1.0 + 2.0 * look.spindle)
        if running:
            look.table_deg = (look.table_deg + dt * 40.0) % 360.0
        flash = look.flash if look.flash and look.flash[1] > self.video_t else None
        look.flash = flash
        progress = 0.0
        if running and look.cycle_s > 0:
            progress = max(0.0, min(1.0, (sim_now - look.cycle_start_s) / look.cycle_s))
        return {
            "active": look.active,
            "phase": look.phase,
            "table_deg": look.table_deg,
            "cycle_progress": progress,
        }

    def _advance_operators(self, dt: float) -> None:
        for op in self.operators.values():
            op.visible = op.id in self.on_shift
            if not op.path:
                continue
            reach = WALK_SPEED * dt
            while op.path and reach > 0:
                tx, ty = op.path[0]
                dx, dy = tx - op.x, ty - op.y
                dist = math.hypot(dx, dy)
                op.heading = math.degrees(math.atan2(dy, dx)) if dist > 1e-6 else op.heading
                if dist <= reach:
                    op.x, op.y, reach = tx, ty, reach - dist
                    op.path.pop(0)
                else:
                    op.x, op.y, reach = op.x + dx / dist * reach, op.y + dy / dist * reach, 0.0
            if not op.path:
                op.heading, op.mode = op.target_heading, "work" if op.machine else "idle"

    def _unit_poses(
        self, sim_now: float, robot: RobotKinematics | None
    ) -> tuple[dict[str, tuple], RobotPose | None]:
        out: dict[str, tuple] = {}
        robot_pose: RobotPose | None = None
        for uid, u in self.units.items():
            if u.hidden or u.pose is None:
                if uid not in self.transfers and uid not in self.jobs:
                    continue
            pose, scale, visible = u.pose, 1.0, True
            job = self.jobs.get(uid)
            tr = self.transfers.get(uid)
            if job is not None and not job.done and robot is not None:
                p = job.progress(sim_now)
                rp = robot.pose(job, p)
                robot_pose = rp
                if rp.holding:
                    pose = (rp.tcp[0], rp.tcp[1], rp.tcp[2] - job.half_height, job.src[3])
                else:
                    pose = job.src if p < 0.5 else job.dst
            elif job is not None and job.done:
                self.jobs.pop(uid, None)
            if tr is not None:
                pose, scale = self._transfer_pose(tr)
                if self.video_t >= tr.start_video + tr.duration:
                    self.transfers.pop(uid, None)
            if pose is None:
                continue
            out[uid] = (pose, scale, visible, u.family, u.machined, u.location)
        if robot is not None and robot_pose is None:
            active = [j for j in self.jobs.values() if not j.done and sim_now >= j.start_s]
            if active:
                job = max(active, key=lambda j: j.start_s)
                robot_pose = robot.pose(job, job.progress(sim_now))
        return out, robot_pose

    def _transfer_pose(self, tr: Transfer) -> tuple[layout.Slot, float]:
        u = max(0.0, min(1.0, (self.video_t - tr.start_video) / tr.duration))
        if tr.mode == "hop":
            s = u * u * (3 - 2 * u)
            lift = 0.28 * math.sin(math.pi * u)
            pose = tuple(a + (b - a) * s for a, b in zip(tr.src, tr.dst))
            return (pose[0], pose[1], pose[2] + lift, tr.dst[3]), 1.0
        if u < 0.5:
            return tr.src, max(0.0, 1.0 - 2.0 * u)
        return tr.dst, max(0.0, 2.0 * u - 1.0)


AISLE_Y = -2.3


def layout_route(a: tuple[float, float], b: tuple[float, float]) -> list[tuple[float, float]]:
    """Walking route between two floor points: out to the front aisle, along it, then in. Both
    benches stand on the east wing, reached from the end of the aisle."""
    if math.hypot(a[0] - b[0], a[1] - b[1]) < 0.05:
        return []
    pts = [(a[0], AISLE_Y), (b[0], AISLE_Y), b]
    route: list[tuple[float, float]] = []
    for p in pts:
        if p != (route[-1] if route else a):
            route.append(p)
    return route
