"""A forecasting dispatcher: the stand-in for the Lodge agent that acts on the cell.

Every `period_s` it copies the live cell, plays the copy forward with a different random seed
(machine faults the real cell is about to have are not known to it), and compares total order
tardiness with and without expediting each open order. If one expedite cuts tardiness by more than
`min_gain_s` it calls the same control API an agent would. Phase 2 swaps `step` for a call into
Lodge; the cell does not change.
"""

from __future__ import annotations

import copy

from cellsim.engine import Cell
from cellsim.types import WorkOrder

ACTOR = "dispatcher-forecast"
FORECAST_SEED_XOR = 0x5EED


class LookaheadPolicy:
    def __init__(
        self,
        cell: Cell,
        period_s: float = 60.0,
        horizon_s: float = 12 * 3600.0,
        min_gain_s: float = 120.0,
    ):
        self.cell, self.period_s, self.horizon_s, self.min_gain_s = (
            cell,
            period_s,
            horizon_s,
            min_gain_s,
        )
        self.next_at = period_s

    def forecast_copy(self) -> Cell:
        """A private copy of the cell that cannot see this run's future random events."""
        live = self.cell
        listeners, log = live.listeners, live.log
        live.listeners, live.log = [], None
        try:
            clone = copy.deepcopy(live)
        finally:
            live.listeners, live.log = listeners, log
        clone.seed = live.seed ^ FORECAST_SEED_XOR
        for m in clone.machines.values():
            m.forced_fail_at = m.forced_repair_s = None
            m.ttf_left_s = clone._draw_ttf(m)
        clone.forced_inspection.clear()
        return clone

    def tardiness_s(self, clone: Cell) -> float:
        """Total seconds past due across all orders, playing the copy to completion or horizon."""
        end = clone.now + self.horizon_s
        while clone.now < end and any(w.status != "COMPLETE" for w in clone.wos.values()):
            clone.run_until(min(clone.now + 1800.0, end))
        return sum(
            max(0.0, (w.completed_s if w.completed_s is not None else clone.now) - w.due_s)
            for w in clone.wos.values()
        )

    def candidates(self) -> list[WorkOrder]:
        return [
            w
            for w in self.cell.wos.values()
            if w.status not in ("PLANNED", "COMPLETE") and w.priority == 0
        ]

    def step(self) -> list[str]:
        """Act if due. Returns the messages of the actions taken, empty when it did nothing."""
        if self.cell.now < self.next_at:
            return []
        self.next_at = self.cell.now + self.period_s
        base = self.tardiness_s(self.forecast_copy())
        if base <= 0.0:
            return []
        best: tuple[float, WorkOrder] | None = None
        for wo in self.candidates():
            trial = self.forecast_copy()
            trial.control.expedite(wo.id, ACTOR)
            gain = base - self.tardiness_s(trial)
            if gain > self.min_gain_s and (best is None or gain > best[0]):
                best = (gain, wo)
        if best is None:
            return []
        gain, wo = best
        result = self.cell.control.expedite(
            wo.id,
            ACTOR,
            f"forecast: expediting {wo.id} cuts total tardiness by {gain / 60:.0f} min",
        )
        return [result.message]
