"""The control surface an agent (or a planner at a console) uses to act on the cell.

Four actions change the schedule: expedite an order, resequence a queue, move a job between
machines, schedule maintenance. Each returns a `ControlResult`, never raises on a bad request, and
emits an `agent_action` event so the action reaches Lodge the same way machine data does.

Two fault-injection calls are for tests and demos, not for agents. They do not emit events: the
plant only reports the consequence (a breakdown, a failed inspection).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cellsim.engine import Cell


@dataclass(frozen=True)
class ControlResult:
    ok: bool
    message: str
    details: dict[str, Any] = field(default_factory=dict)


class CellControl:
    def __init__(self, cell: Cell):
        self.cell = cell

    def _result(
        self,
        action: str,
        actor: str,
        reason: str,
        args: dict[str, Any],
        ok: bool,
        message: str,
        **details: Any,
    ) -> ControlResult:
        self.cell.emit(
            "agent_action",
            None,
            actor=actor,
            action=action,
            args=args,
            ok=ok,
            message=message,
            reason=reason,
        )
        self.cell._schedule(self.cell.now, "kick", None)
        return ControlResult(ok, message, details)

    # ------------------------------------------------------------------ agent actions

    def expedite(self, wo_id: str, actor: str = "agent", reason: str = "") -> ControlResult:
        args = {"wo": wo_id}
        wo = self.cell.wos.get(wo_id)
        if wo is None:
            return self._result("expedite", actor, reason, args, False, f"unknown order {wo_id}")
        if wo.status == "COMPLETE":
            return self._result("expedite", actor, reason, args, False, f"{wo_id} is complete")
        if wo.priority == 1:
            return self._result(
                "expedite", actor, reason, args, False, f"{wo_id} already expedited"
            )
        wo.priority = 1
        self.cell.emit("wo_priority_changed", None, wo=wo_id, priority=1, previous=0)
        return self._result("expedite", actor, reason, args, True, f"{wo_id} expedited")

    def resequence(
        self, machine_or_class: str, wo_ids: list[str], actor: str = "agent", reason: str = ""
    ) -> ControlResult:
        """Put the named orders first, in the given order, in the queue for a machine or class."""
        args = {"queue": machine_or_class, "order": list(wo_ids)}
        cls = (
            self.cell.specs[machine_or_class].resource_class
            if (machine_or_class in self.cell.specs)
            else machine_or_class
        )
        if cls not in self.cell.queues:
            return self._result("resequence", actor, reason, args, False, f"no queue {cls}")
        waiting = self.cell.queues[cls]
        missing = [w for w in wo_ids if not any(t.wo_id == w for t in waiting)]
        if missing:
            return self._result(
                "resequence", actor, reason, args, False, f"no waiting work for {missing} in {cls}"
            )
        for task in waiting:
            task.rank = wo_ids.index(task.wo_id) if task.wo_id in wo_ids else None
        return self._result(
            "resequence", actor, reason, args, True, f"{cls} queue resequenced", order=list(wo_ids)
        )

    def move_job(
        self, wo_id: str, to_machine: str, actor: str = "agent", reason: str = ""
    ) -> ControlResult:
        """Pin the order's waiting batches in the target machine's class to that machine."""
        args = {"wo": wo_id, "machine": to_machine}
        spec = self.cell.specs.get(to_machine)
        if spec is None:
            return self._result(
                "move_job", actor, reason, args, False, f"unknown machine {to_machine}"
            )
        tasks = [t for t in self.cell.queues[spec.resource_class] if t.wo_id == wo_id]
        if not tasks:
            return self._result(
                "move_job",
                actor,
                reason,
                args,
                False,
                f"{wo_id} has no waiting batch for {spec.resource_class}",
            )
        for task in tasks:
            task.pinned = to_machine
        return self._result(
            "move_job",
            actor,
            reason,
            args,
            True,
            f"{wo_id} moved to {to_machine}",
            batches=len(tasks),
        )

    def schedule_maintenance(
        self,
        machine_id: str,
        start_s: float,
        duration_s: float,
        actor: str = "agent",
        reason: str = "",
    ) -> ControlResult:
        """Planned downtime at the first unit boundary at or after start_s. Resets the failure
        clock and the tool."""
        args = {"machine": machine_id, "start_s": start_s, "duration_s": duration_s}
        m = self.cell.machines.get(machine_id)
        if m is None or duration_s <= 0:
            return self._result(
                "schedule_maintenance",
                actor,
                reason,
                args,
                False,
                "unknown machine or non-positive duration",
            )
        start = max(start_s, self.cell.now)
        m.maint.append((start, duration_s))
        m.maint.sort()
        self.cell._schedule(start, "kick", None)
        self.cell.emit(
            "maintenance_scheduled", machine_id, start=self.cell._iso(start), duration_s=duration_s
        )
        return self._result(
            "schedule_maintenance",
            actor,
            reason,
            args,
            True,
            f"maintenance on {machine_id} at {self.cell._iso(start)}",
        )

    # ------------------------------------------------------------------ fault injection

    def inject_breakdown(self, machine_id: str, at_s: float, repair_s: float) -> None:
        """The machine breaks down the first time it is cutting at or after at_s."""
        m = self.cell.machines[machine_id]
        m.forced_fail_at, m.forced_repair_s = at_s, repair_s

    def force_inspection_fail(self, unit_id: str, disposition: str = "rework") -> None:
        """The part's first CMM inspection fails with the given disposition (rework or scrap)."""
        if disposition not in ("rework", "scrap"):
            raise ValueError("disposition must be rework or scrap")
        self.cell.forced_inspection[unit_id] = disposition
