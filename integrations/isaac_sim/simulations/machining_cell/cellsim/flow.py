"""Work-order flow: release, material, routing between operations, inspection, rework, scrap.

A mixin for `Cell`. It owns the queues and everything that happens to parts between machines.
Machine behaviour (steps, operators, breakdowns) lives in `engine.py`.
"""

from __future__ import annotations

from dataclasses import replace

from cellsim.catalog import CMM_WEAR_FAIL_GAIN, FAMILIES, FamilySpec, OpSpec
from cellsim.types import MachineRuntime, Task, Unit, WorkOrder

SUPPLIER, RAW_RACK, SCRAP, SHIPPED = "SUPPLIER", "RACK_RAW", "SCRAP", "SHIPPED"


def staging(resource_class: str) -> str:
    return f"WIP:{resource_class}"


class FlowMixin:
    def add_work_order(self, order: WorkOrder) -> None:
        """Release an order into the cell. The cell keeps its own copy, so one order definition
        can seed many runs."""
        wo = replace(order)
        if wo.id in self.wos:
            raise ValueError(f"work order {wo.id} already exists")
        if wo.family not in FAMILIES:
            raise ValueError(f"unknown part family {wo.family!r}")
        if wo.qty < 1:
            raise ValueError("work order quantity must be at least 1")
        self.wos[wo.id] = wo
        self._schedule(max(wo.release_s, self.now), "release", wo.id)
        self._schedule(max(wo.due_s, self.now), "due", wo.id)

    def family(self, wo_id: str) -> FamilySpec:
        return FAMILIES[self.wos[wo_id].family]

    def op_of(self, task: Task) -> OpSpec:
        return self.family(task.wo_id).ops[task.op_idx]

    # ------------------------------------------------------------------ units and tasks

    def _new_unit(self, wo: WorkOrder, kind: str, location: str) -> Unit:
        suffix = "R" if kind == "remake" else ""
        unit = Unit(f"{wo.id}-{wo.next_unit:03d}{suffix}", wo.id, kind, 0, location)
        wo.next_unit += 1
        return unit

    def _move(self, unit: Unit, to: str) -> None:
        if unit.location == to:
            return
        self.emit(
            "part_moved",
            None,
            unit=unit.id,
            wo=unit.wo_id,
            family=self.wos[unit.wo_id].family,
            source=unit.location,
            to=to,
        )
        unit.location = to

    def _enqueue(self, task: Task) -> None:
        op = self.op_of(task)
        if task.op_idx > 0 or task.kind == "rework":
            for unit in task.units:
                self._move(unit, staging(op.resource_class))
        self.queues[op.resource_class].append(task)

    def _make_task(self, wo_id: str, op_idx: int, kind: str, units: list[Unit]) -> Task:
        self._task_seq += 1
        return Task(self._task_seq, wo_id, op_idx, kind, units, self.now)

    def _route(self, task: Task, units: list[Unit], next_idx: int) -> None:
        if units:
            self._enqueue(self._make_task(task.wo_id, next_idx, "normal", units))

    # ------------------------------------------------------------------ event handlers

    def _on_release(self, wo_id: str) -> None:
        wo, fam = self.wos[wo_id], self.family(wo_id)
        wo.status = "RELEASED"
        self.emit(
            "wo_released",
            None,
            wo=wo.id,
            family=wo.family,
            label=fam.label,
            qty=wo.qty,
            due=self._iso(wo.due_s),
            customer=wo.customer,
            part_no=wo.part_no,
            priority=wo.priority,
        )
        units = [self._new_unit(wo, "normal", SUPPLIER) for _ in range(wo.qty)]
        for i in range(0, len(units), fam.batch_size):
            self.queues[fam.ops[0].resource_class].append(
                self._make_task(wo.id, 0, "normal", units[i : i + fam.batch_size])
            )
        self._schedule(max(wo.material_at, self.now), "material", wo.id)

    def _on_material(self, wo_id: str) -> None:
        wo = self.wos[wo_id]
        wo.material_arrived = True
        wo.status = "READY"
        self.emit(
            "wo_material_received",
            None,
            wo=wo.id,
            qty=wo.qty,
            delayed_s=max(0.0, wo.material_at - wo.release_s),
        )
        for task in list(self.queues[self.family(wo_id).ops[0].resource_class]):
            if task.wo_id == wo_id:
                for unit in task.units:
                    self._move(unit, RAW_RACK)

    def _on_due(self, wo_id: str) -> None:
        wo = self.wos[wo_id]
        if wo.status != "COMPLETE":
            wo.late = True
            self.emit(
                "wo_late",
                None,
                wo=wo.id,
                due=self._iso(wo.due_s),
                remaining=wo.qty - wo.shipped,
                status=wo.status,
            )

    # ------------------------------------------------------------------ queue

    def _sort_key(self, task: Task) -> tuple:
        wo = self.wos[task.wo_id]
        rank = task.rank if task.rank is not None else 10**6
        return (rank, -wo.priority, wo.due_s, task.created_s, task.id)

    def _eligible(self, task: Task, machine_id: str) -> bool:
        if task.pinned not in (None, machine_id):
            return False
        if task.op_idx == 0 and task.kind == "normal":
            return self.wos[task.wo_id].material_arrived
        return True

    def queue_for(self, machine_id: str) -> list[Task]:
        """Eligible waiting tasks for a machine, best first."""
        cls = self.specs[machine_id].resource_class
        return sorted(
            (t for t in self.queues[cls] if self._eligible(t, machine_id)), key=self._sort_key
        )

    def _pick(self, m: MachineRuntime) -> Task | None:
        waiting = self.queue_for(m.id)
        if not waiting:
            return None
        task = waiting[0]
        self.queues[self.specs[m.id].resource_class].remove(task)
        return task

    # ------------------------------------------------------------------ completion

    def _finish_task(self, m: MachineRuntime, task: Task) -> None:
        op = self.op_of(task)
        self.emit(
            "wo_operation_completed",
            m.id,
            wo=task.wo_id,
            op=op.name,
            op_idx=task.op_idx,
            kind=task.kind,
            units=[u.id for u in task.units],
        )
        if op.resource_class == "cmm":
            self._route(task, task.passed, task.op_idx + 1)
            self._send_rework(task)
            self._send_remake(task)
        elif op.resource_class == "pack":
            self._maybe_complete(self.wos[task.wo_id])
        else:
            self._route(task, task.units, task.op_idx + 1)

    def _send_rework(self, task: Task) -> None:
        if not task.to_rework:
            return
        wo, fam = self.wos[task.wo_id], self.family(task.wo_id)
        wo.reworked += len(task.to_rework)
        self._enqueue(self._make_task(wo.id, fam.last_machining_index(), "rework", task.to_rework))

    def _send_remake(self, task: Task) -> None:
        if not task.to_scrap:
            return
        wo = self.wos[task.wo_id]
        for unit in task.to_scrap:
            wo.scrapped += 1
            self._move(unit, SCRAP)
        fresh = [self._new_unit(wo, "remake", "STOCK") for _ in task.to_scrap]
        for unit in fresh:
            self._move(unit, RAW_RACK)
        self._enqueue(self._make_task(wo.id, 0, "remake", fresh))

    def _ship(self, unit: Unit) -> None:
        wo = self.wos[unit.wo_id]
        self._move(unit, SHIPPED)
        wo.shipped += 1

    def _maybe_complete(self, wo: WorkOrder) -> None:
        if wo.shipped >= wo.qty and wo.status != "COMPLETE":
            wo.status = "COMPLETE"
            wo.completed_s = self.now
            self.emit(
                "wo_completed",
                None,
                wo=wo.id,
                shipped=wo.shipped,
                scrapped=wo.scrapped,
                reworked=wo.reworked,
                due=self._iso(wo.due_s),
                completed=self._iso(self.now),
                on_time=self.now <= wo.due_s,
                lateness_s=round(self.now - wo.due_s, 1),
            )

    def _inspect(self, m: MachineRuntime, task: Task, unit: Unit) -> None:
        fam = self.family(unit.wo_id)
        unit.attempt += 1
        p_fail = fam.cmm_fail_base + CMM_WEAR_FAIL_GAIN * unit.wear_at_cut**2
        rng = self._rng("cmm", unit.id, unit.attempt)
        u, share, dev = rng.random(), rng.random(), rng.random()
        forced = self.forced_inspection.pop(unit.id, None) if unit.attempt == 1 else None
        failed = forced is not None or u < p_fail
        if not failed:
            disposition, measured = "accept", fam.nominal_mm + fam.tol_mm * (dev * 1.6 - 0.8)
            task.passed.append(unit)
        else:
            reworkable = unit.attempt == 1 and share < fam.rework_share
            disposition = forced or ("rework" if reworkable else "scrap")
            sign = 1.0 if share > 0.5 else -1.0
            measured = fam.nominal_mm + sign * fam.tol_mm * (1.15 + dev)
            (task.to_rework if disposition == "rework" else task.to_scrap).append(unit)
        self.emit(
            "inspection_result",
            m.id,
            wo=unit.wo_id,
            unit=unit.id,
            family=fam.key,
            attempt=unit.attempt,
            result="FAIL" if failed else "PASS",
            disposition=disposition,
            feature=fam.feature,
            nominal_mm=fam.nominal_mm,
            measured_mm=round(measured, 4),
            deviation_mm=round(measured - fam.nominal_mm, 4),
            tolerance_mm=fam.tol_mm,
            origin_machine=unit.last_machine,
            tool_wear_pct=round(unit.wear_at_cut * 100, 1),
        )
