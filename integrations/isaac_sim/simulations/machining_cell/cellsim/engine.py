"""The cell's discrete-event engine: machines, operators, breakdowns, tool wear, maintenance.

Deterministic from a seed. Every random draw is keyed by what it describes (machine and failure
number, unit and inspection attempt), never by the order events happen to run in. That is what lets
a test change the schedule with an agent action and compare outcomes against an untouched run.
"""

from __future__ import annotations

import heapq
import math
import random
from typing import Any, Callable

from cellsim.catalog import (
    EPOCH_SECONDS_OF_DAY,
    MACHINE_BY_ID,
    MACHINES,
    OPERATORS,
    REWORK_CYCLE_FRACTION,
    SECONDS_PER_DAY,
    SHIFT_HOURS,
    OpSpec,
)
from cellsim.catalog import (
    MACHINING_CLASSES as MACHINING,
)
from cellsim.control import CellControl
from cellsim.events import Event, iso_time
from cellsim.flow import FlowMixin
from cellsim.types import DOWN, IDLE, RUN, SETUP, MachineRuntime, Step, Task

COBOT = "COBOT1"
BREAKDOWN_CAUSES = (
    "spindle_bearing_alarm",
    "coolant_pump_fault",
    "axis_servo_fault",
    "atc_arm_jam",
    "hydraulic_pressure_low",
    "door_interlock_fault",
)
STEP_STATE = {
    "setup": (SETUP, "changeover"),
    "tool_change": (SETUP, "tool_change"),
    "load": (IDLE, "loading"),
    "unload": (IDLE, "unloading"),
    "run": (RUN, "cycle"),
    "maintenance": (DOWN, "planned_maintenance"),
}
SHIFT_TICK_S = 900.0  # re-check operator availability at every quarter hour


class Cell(FlowMixin):
    def __init__(
        self,
        seed: int = 1,
        cycle_scale: float = 1.0,
        telemetry_period_s: float = 30.0,
        record: bool = True,
    ):
        self.seed, self.scale, self.telemetry_period_s = seed, cycle_scale, telemetry_period_s
        self.now = 0.0
        self.specs = MACHINE_BY_ID
        self.machines = {s.id: MachineRuntime(s.id) for s in MACHINES}
        self.queues: dict[str, list[Task]] = {s.resource_class: [] for s in MACHINES}
        self.wos: dict = {}
        self.operator_on: dict[str, str | None] = {o.id: None for o in OPERATORS}
        self.forced_inspection: dict[str, str] = {}
        self.listeners: list[Callable[[Event], None]] = []
        self.log: list[Event] | None = [] if record else None
        self._heap: list[tuple[float, int, str, Any]] = []
        self._order = 0
        self._ev_seq = 0
        self._task_seq = 0
        self._started = False
        self.control = CellControl(self)
        for m in self.machines.values():
            m.ttf_left_s = self._draw_ttf(m)

    # ------------------------------------------------------------------ plumbing

    def _rng(self, *key: Any) -> random.Random:
        return random.Random("|".join(str(k) for k in (self.seed, *key)))

    def _iso(self, t: float) -> str:
        return iso_time(t)

    def _schedule(self, t: float, kind: str, payload: Any) -> None:
        self._order += 1
        heapq.heappush(self._heap, (max(t, self.now), self._order, kind, payload))

    def emit(self, kind: str, device: str | None, /, **data: Any) -> Event:
        self._ev_seq += 1
        ev = Event(self._ev_seq, self.now, kind, device, data)
        if self.log is not None:
            self.log.append(ev)
        for listener in self.listeners:
            listener(ev)
        return ev

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        for spec in MACHINES:
            self.emit("device_birth", spec.id, resource_class=spec.resource_class, label=spec.label)
            self._emit_state(self.machines[spec.id])
        self.emit("device_birth", COBOT, resource_class="cobot", label="Collaborative robot")
        self.emit("machine_state", COBOT, state=IDLE, reason="waiting")
        self._schedule(0.0, "telemetry", None)
        self._schedule(0.0, "shift", None)

    def close(self) -> None:
        for spec in MACHINES:
            self.emit("device_death", spec.id, resource_class=spec.resource_class, label=spec.label)
        self.emit("device_death", COBOT, resource_class="cobot", label="Collaborative robot")

    def run_until(self, t: float) -> None:
        self.start()
        handlers = {
            "release": self._on_release,
            "material": self._on_material,
            "due": self._on_due,
            "step_end": self._on_step_end,
            "failure": self._on_failure,
            "repair": self._on_repair,
            "telemetry": self._on_telemetry,
            "shift": self._on_shift,
            "kick": self._on_kick,
        }
        while self._heap and self._heap[0][0] <= t:
            when, _, kind, payload = heapq.heappop(self._heap)
            self.now = when
            handlers[kind](payload)
            self._kick()
        self.now = max(self.now, t)

    # ------------------------------------------------------------------ calendar

    def operators_on_shift(self, t: float | None = None) -> list[str]:
        s = EPOCH_SECONDS_OF_DAY + (self.now if t is None else t)
        if int(s // SECONDS_PER_DAY) % 7 >= 5:
            return []
        hour = (s % SECONDS_PER_DAY) / 3600.0
        return [
            o.id for o in OPERATORS if SHIFT_HOURS[o.shift][0] <= hour < SHIFT_HOURS[o.shift][1]
        ]

    def _acquire(self, m: MachineRuntime) -> str | None:
        for op in self.operators_on_shift():
            if self.operator_on[op] is None:
                self.operator_on[op] = m.id
                return op
        return None

    def _on_shift(self, _: Any) -> None:
        self._schedule(self.now + SHIFT_TICK_S, "shift", None)

    def _on_kick(self, _: Any) -> None:
        pass  # the loop's _kick() after every event is the work

    # ------------------------------------------------------------------ state and telemetry

    def _emit_state(self, m: MachineRuntime) -> None:
        task = m.task
        unit = task.units[m.unit_i].id if task and m.unit_i < len(task.units) else None
        self.emit(
            "machine_state",
            m.id,
            state=m.state,
            reason=m.reason,
            wo=task.wo_id if task else None,
            unit=unit,
            operator=m.operator,
        )

    def _set_state(self, m: MachineRuntime, state: str, reason: str) -> None:
        if (m.state, m.reason) == (state, reason):
            return
        m.in_state_s[m.state] = m.in_state_s.get(m.state, 0.0) + self.now - m.state_since
        m.state, m.reason, m.state_since = state, reason, self.now
        self._emit_state(m)

    def _tool_wear_now(self, m: MachineRuntime) -> float:
        spec = self.specs[m.id]
        if not spec.tool_life_s or not m.step or m.step.kind != "run":
            return m.wear
        return m.wear + (self.now - m.step.started_s) / (spec.tool_life_s * self.scale)

    def spindle_sample(self, m: MachineRuntime) -> tuple[float, float]:
        """(load %, rpm) right now. A pure function of time, so it needs no random state."""
        spec = self.specs[m.id]
        if m.state != RUN or m.task is None:
            return 0.0, 0.0
        phase = sum(ord(c) for c in m.id)
        wave = 0.84 + 0.10 * math.sin(self.now / 2.7 + phase) + 0.05 * math.sin(self.now / 0.83)
        load = self.op_of(m.task).load_pct * wave + 14.0 * self._tool_wear_now(m)
        load = max(0.0, min(100.0, load))
        return round(load, 1), round(spec.spindle_rpm * (0.55 + 0.4 * load / 100.0), 0)

    def _on_telemetry(self, _: Any) -> None:
        for spec in MACHINES:
            m = self.machines[spec.id]
            load, rpm = self.spindle_sample(m)
            power = (
                spec.power_kw * (0.15 + 0.85 * load / 100.0)
                if m.state == RUN
                else (spec.power_kw * 0.15)
            )
            self.emit(
                "telemetry",
                spec.id,
                state=m.state,
                spindle_load_pct=load,
                spindle_rpm=rpm if spec.spindle_rpm else None,
                tool_no=m.tool_no,
                tool_wear_pct=round(min(self._tool_wear_now(m), 9.99) * 100, 1)
                if spec.tool_life_s
                else None,
                power_kw=round(power, 2),
                part_count=m.part_count,
            )
        self._schedule(self.now + self.telemetry_period_s, "telemetry", None)

    # ------------------------------------------------------------------ failures

    def _draw_ttf(self, m: MachineRuntime) -> float:
        mtbf = self.specs[m.id].mtbf_run_s * self.scale
        if mtbf <= 0:
            return math.inf
        m.fail_index += 1
        return self._rng("ttf", m.id, m.fail_index).expovariate(1.0 / mtbf)

    def _repair_s(self, m: MachineRuntime) -> float:
        if m.forced_repair_s is not None:
            seconds, m.forced_repair_s = m.forced_repair_s, None
            return seconds
        median = self.specs[m.id].mttr_median_s * self.scale
        return median * math.exp(self._rng("repair", m.id, m.breakdowns).gauss(0.0, 0.45))

    def _on_failure(self, payload: tuple[str, int, str]) -> None:
        m = self.machines[payload[0]]
        if m.step is None or m.step.gen != payload[1]:
            return
        step, spec = m.step, self.specs[m.id]
        elapsed = self.now - step.started_s
        m.ttf_left_s -= elapsed
        if spec.tool_life_s:
            m.wear += elapsed / (spec.tool_life_s * self.scale)
        m.paused = Step("run", self.now, step.duration_s - elapsed, 0)
        m.step, m.gen = None, m.gen + 1
        if payload[2] == "natural":
            m.ttf_left_s = self._draw_ttf(m)
        else:
            m.forced_fail_at = None
        repair = self._repair_s(m)
        cause = self._rng("cause", m.id, m.breakdowns).choice(BREAKDOWN_CAUSES)
        m.breakdowns += 1
        self._set_state(m, DOWN, "breakdown")
        self.emit(
            "breakdown",
            m.id,
            cause=cause,
            wo=m.task.wo_id if m.task else None,
            expected_repair_s=round(repair, 1),
        )
        self._schedule(self.now + repair, "repair", (m.id, repair))
        if spec.cobot:
            self._cobot_state("IDLE", "waiting")

    def _on_repair(self, payload: tuple[str, float]) -> None:
        m = self.machines[payload[0]]
        self.emit("repaired", m.id, downtime_s=round(payload[1], 1))
        paused, m.paused = m.paused, None
        if paused is not None:
            self._begin_run(m, paused.duration_s, resume=True)
        else:
            self._set_state(m, IDLE, "no_work")

    # ------------------------------------------------------------------ steps

    def _cobot_state(self, state: str, reason: str) -> None:
        self.emit("machine_state", COBOT, state=state, reason=reason)

    def _duration(
        self, m: MachineRuntime, kind: str, op: OpSpec | None, task: Task | None
    ) -> float:
        spec = self.specs[m.id]
        if kind == "tool_change":
            return spec.tool_change_s * self.scale
        assert op is not None and task is not None
        if kind == "setup":
            return op.setup_s * self.scale
        if kind == "load":
            return op.load_s * self.scale
        if kind == "unload":
            return op.unload_s * self.scale
        rework = REWORK_CYCLE_FRACTION if task.kind == "rework" else 1.0
        return op.cycle_s * spec.speed_factor * self.scale * rework

    def _begin(self, m: MachineRuntime, kind: str, duration: float, needs_operator: bool) -> None:
        operator = None
        if needs_operator:
            operator = self._acquire(m)
            if operator is None:
                if m.wait_since is None:
                    m.wait_since = self.now
                self._set_state(m, IDLE, "waiting_operator")
                return
            self.emit("operator_assigned", m.id, operator=operator, activity=kind)
        m.wait_since = None
        m.operator = operator
        m.gen += 1
        m.step = Step(kind, self.now, duration, m.gen, operator)
        if kind == "run":
            self._begin_run(m, duration, resume=False)
            return
        self._set_state(m, *STEP_STATE[kind])
        self._announce(m, kind, duration)
        self._schedule(self.now + duration, "step_end", (m.id, m.gen))

    def _begin_run(self, m: MachineRuntime, duration: float, resume: bool) -> None:
        if resume:
            m.gen += 1
            m.step = Step("run", self.now, duration, m.gen, None)
        task = m.task
        assert task is not None
        unit = task.units[m.unit_i]
        op = self.op_of(task)
        self._set_state(m, RUN, "cycle")
        if not resume:
            self._announce(m, "run", duration)
        elif self.specs[m.id].cobot:
            self._cobot_state("IDLE", "waiting")
        fail_in, cause = m.ttf_left_s, "natural"
        if m.forced_fail_at is not None and max(0.0, m.forced_fail_at - self.now) < fail_in:
            fail_in, cause = max(0.0, m.forced_fail_at - self.now), "forced"
        if fail_in < duration:
            self._schedule(self.now + fail_in, "failure", (m.id, m.gen, cause))
        else:
            self._schedule(self.now + duration, "step_end", (m.id, m.gen))
        m.run_cycle_s = duration
        m.load_pct = op.load_pct
        if op.resource_class in MACHINING:
            unit.last_machine = m.id

    def _announce(self, m: MachineRuntime, kind: str, duration: float) -> None:
        """MES facts at the start of a step."""
        task = m.task
        spec = self.specs[m.id]
        op = self.op_of(task) if task else None
        unit = task.units[m.unit_i] if task and m.unit_i < len(task.units) else None
        if kind == "setup" and op:
            self.emit(
                "setup_started",
                m.id,
                wo=task.wo_id,
                to_setup=op.name,
                from_setup=m.setup_key[1] if m.setup_key else None,
                duration_s=duration,
            )
        elif kind == "run" and op and unit:
            wo = self.wos[task.wo_id]
            if wo.started_s is None:
                wo.started_s, wo.status = self.now, "IN_PROGRESS"
                self.emit("wo_started", None, wo=wo.id, machine=m.id)
            self.emit(
                "cycle_started",
                m.id,
                wo=wo.id,
                unit=unit.id,
                op=op.name,
                cycle_s=round(duration, 1),
                kind=task.kind,
            )
        elif kind in ("load", "unload") and spec.cobot and unit:
            where = (unit.location, m.id) if kind == "load" else (m.id, f"OUT:{m.id}")
            self.emit(
                "cobot_action",
                COBOT,
                action=kind,
                machine=m.id,
                unit=unit.id,
                source=where[0],
                to=where[1],
                duration_s=round(duration, 1),
            )
            self._cobot_state("RUN", kind)
        elif kind == "maintenance":
            self.emit("maintenance_started", m.id, duration_s=duration)

    def _on_step_end(self, payload: tuple[str, int]) -> None:
        m = self.machines[payload[0]]
        if m.step is None or m.step.gen != payload[1]:
            return
        step, spec = m.step, self.specs[m.id]
        m.step = None
        if step.operator:
            self.emit("operator_released", m.id, operator=step.operator, activity=step.kind)
            self.operator_on[step.operator] = None
            m.operator = None
        getattr(self, f"_end_{step.kind}")(m, step)
        if spec.cobot and step.kind in ("load", "unload"):
            self._cobot_state("IDLE", "waiting")

    def _end_setup(self, m: MachineRuntime, step: Step) -> None:
        task = m.task
        assert task is not None
        m.setup_key, m.setup_ready, m.setups = self._setup_key(task), True, m.setups + 1
        self.emit(
            "setup_completed",
            m.id,
            wo=task.wo_id,
            setup=m.setup_key[1],
            duration_s=round(step.duration_s, 1),
        )

    def _end_tool_change(self, m: MachineRuntime, step: Step) -> None:
        self.emit(
            "tool_changed", m.id, tool_no=m.tool_no + 1, wear_pct_before=round(m.wear * 100, 1)
        )
        m.wear, m.tool_no, m.tool_changes = 0.0, m.tool_no + 1, m.tool_changes + 1

    def _end_load(self, m: MachineRuntime, step: Step) -> None:
        task = m.task
        assert task is not None
        self._move(task.units[m.unit_i], m.id)
        m.phase = "loaded"

    def _end_run(self, m: MachineRuntime, step: Step) -> None:
        task, spec = m.task, self.specs[m.id]
        assert task is not None
        unit, op = task.units[m.unit_i], self.op_of(task)
        m.ttf_left_s -= step.duration_s
        if spec.tool_life_s:
            m.wear += step.duration_s / (spec.tool_life_s * self.scale)
            if op.resource_class in MACHINING:
                unit.wear_at_cut = max(unit.wear_at_cut, m.wear)
        m.phase, m.part_count = "ran", m.part_count + 1
        self.emit(
            "cycle_completed",
            m.id,
            wo=task.wo_id,
            unit=unit.id,
            op=op.name,
            cycle_s=round(step.duration_s, 1),
            part_count=m.part_count,
        )
        if op.resource_class == "cmm":
            self._inspect(m, task, unit)
        if spec.attended_run:
            self._end_unload(m, step)

    def _end_unload(self, m: MachineRuntime, step: Step) -> None:
        task = m.task
        assert task is not None
        unit, op = task.units[m.unit_i], self.op_of(task)
        m.phase, m.unit_i = None, m.unit_i + 1
        if op.resource_class == "pack":
            self._ship(unit)
        else:
            self._move(unit, f"OUT:{m.id}")

    def _end_maintenance(self, m: MachineRuntime, step: Step) -> None:
        m.wear, m.tool_no = 0.0, m.tool_no + 1
        m.ttf_left_s = self._draw_ttf(m)
        self.emit("maintenance_completed", m.id, duration_s=round(step.duration_s, 1))

    # ------------------------------------------------------------------ dispatch

    def _setup_key(self, task: Task) -> tuple[str, str]:
        return (self.wos[task.wo_id].family, self.op_of(task).name)

    def _kick(self) -> None:
        """Let every free machine try to start something, until nothing changes."""
        for _ in range(len(self.machines) + 2):
            before = self._signature()
            order = sorted(
                self.machines.values(),
                key=lambda m: (m.wait_since is None, m.wait_since or 0.0, m.id),
            )
            for m in order:
                self._advance(m)
            if self._signature() == before:
                return

    def _signature(self) -> tuple:
        return (
            self._order,
            tuple(
                (m.state, m.reason, m.gen, id(m.task), m.unit_i, m.phase)
                for m in self.machines.values()
            ),
            tuple(len(q) for q in self.queues.values()),
        )

    def _advance(self, m: MachineRuntime) -> None:
        spec = self.specs[m.id]
        if m.step is not None or (m.state == DOWN and m.reason == "breakdown"):
            return
        if m.phase is None and m.maint and m.maint[0][0] <= self.now:
            _, duration = m.maint.pop(0)
            self._begin(m, "maintenance", duration, False)
            return
        if m.task is None:
            m.task = self._pick(m)
            if m.task is None:
                self._set_state(m, IDLE, "no_work")
                return
            m.unit_i, m.phase, m.setup_ready = 0, None, False
        task = m.task
        op = self.op_of(task)
        if not m.setup_ready:
            if m.setup_key == self._setup_key(task) or op.setup_s == 0:
                m.setup_key, m.setup_ready = self._setup_key(task), True
            else:
                self._begin(m, "setup", self._duration(m, "setup", op, task), True)
                return
        if m.unit_i >= len(task.units):
            m.task = None
            m.setup_ready = False
            self._finish_task(m, task)
            self._set_state(m, IDLE, "no_work")
            return
        manual = not spec.cobot and not spec.attended_run
        if m.phase is None:
            if spec.tool_life_s and m.wear >= 1.0:
                self._begin(
                    m,
                    "tool_change",
                    self._duration(m, "tool_change", None, None),
                    spec.tool_change_needs_operator,
                )
            elif spec.attended_run:
                self._begin(m, "run", self._duration(m, "run", op, task), True)
            else:
                self._begin(m, "load", self._duration(m, "load", op, task), manual)
        elif m.phase == "loaded":
            self._begin(m, "run", self._duration(m, "run", op, task), False)
        else:
            self._begin(m, "unload", self._duration(m, "unload", op, task), manual)

    # ------------------------------------------------------------------ views

    def snapshot(self) -> dict[str, Any]:
        """What an agent or dashboard can read right now."""
        machines = {}
        for m in self.machines.values():
            load, _ = self.spindle_sample(m)
            machines[m.id] = {
                "state": m.state,
                "reason": m.reason,
                "wo": m.task.wo_id if m.task else None,
                "operator": m.operator,
                "tool_wear_pct": round(self._tool_wear_now(m) * 100, 1),
                "spindle_load_pct": load,
                "part_count": m.part_count,
                "queue": [(t.wo_id, t.op_idx, len(t.units)) for t in self.queue_for(m.id)],
            }
        wos = {
            w.id: {
                "status": w.status,
                "qty": w.qty,
                "shipped": w.shipped,
                "due_s": w.due_s,
                "priority": w.priority,
                "scrapped": w.scrapped,
                "late": w.late,
            }
            for w in self.wos.values()
        }
        return {
            "t": self.now,
            "iso": self._iso(self.now),
            "machines": machines,
            "work_orders": wos,
            "operators_on_shift": self.operators_on_shift(),
        }

    def summary(self) -> dict[str, Any]:
        done = [w for w in self.wos.values() if w.status == "COMPLETE"]
        util = {}
        for m in self.machines.values():
            seconds = dict(m.in_state_s)
            seconds[m.state] = seconds.get(m.state, 0.0) + self.now - m.state_since
            util[m.id] = {k: round(v / max(self.now, 1.0), 4) for k, v in seconds.items()}
        return {
            "t": self.now,
            "completed": len(done),
            "on_time": sum(1 for w in done if (w.completed_s or 0) <= w.due_s),
            "late_open": sum(1 for w in self.wos.values() if w.late and w.status != "COMPLETE"),
            "scrapped": sum(w.scrapped for w in self.wos.values()),
            "reworked": sum(w.reworked for w in self.wos.values()),
            "shipped": sum(w.shipped for w in self.wos.values()),
            "breakdowns": {m.id: m.breakdowns for m in self.machines.values()},
            "setups": {m.id: m.setups for m in self.machines.values()},
            "tool_changes": {m.id: m.tool_changes for m in self.machines.values()},
            "utilization": util,
        }
