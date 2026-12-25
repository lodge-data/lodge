"""Small builders and queries shared by the cell tests."""

from __future__ import annotations

from cellsim import Cell, WorkOrder

HOUR = 3600.0
DAY = 86400.0


def make_cell(orders: list[WorkOrder], seed: int = 1, **kw) -> Cell:
    kw.setdefault("telemetry_period_s", 3600.0)  # tests read events, not 30 s sample streams
    cell = Cell(seed=seed, **kw)
    for wo in orders:
        cell.add_work_order(wo)
    return cell


def events(cell: Cell, kind: str, device: str | None = None, **match) -> list:
    return [
        e
        for e in cell.log
        if e.kind == kind
        and (device is None or e.device == device)
        and all(e.data.get(k) == v for k, v in match.items())
    ]


def machine_states(cell: Cell, machine: str) -> list[tuple[float, str, str]]:
    return [
        (e.t, e.data["state"], e.data["reason"])
        for e in cell.log
        if e.kind == "machine_state" and e.device == machine
    ]


def ops_of_unit(cell: Cell, unit_id: str) -> list[str]:
    return [e.data["op"] for e in events(cell, "cycle_completed", unit=unit_id)]
