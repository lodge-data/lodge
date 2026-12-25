"""Records the engine passes around. Plain dataclasses, no behaviour."""

from __future__ import annotations

from dataclasses import dataclass, field

# Machine states as MTConnect-style execution values, plus the reason that explains them.
RUN, IDLE, SETUP, DOWN = "RUN", "IDLE", "SETUP", "DOWN"


@dataclass
class WorkOrder:
    id: str
    family: str
    qty: int
    due_s: float
    release_s: float = 0.0
    customer: str = ""
    part_no: str = ""
    material_ready_s: float | None = None  # None means material is in stock at release
    priority: int = 0  # 0 normal, 1 expedited
    # runtime
    status: str = "PLANNED"
    next_unit: int = 1
    shipped: int = 0
    scrapped: int = 0
    reworked: int = 0
    started_s: float | None = None
    completed_s: float | None = None
    material_arrived: bool = False
    late: bool = False

    @property
    def material_at(self) -> float:
        return self.release_s if self.material_ready_s is None else self.material_ready_s


@dataclass
class Unit:
    id: str
    wo_id: str
    kind: str = "normal"  # normal | remake
    attempt: int = 0  # inspection attempts so far
    location: str = "RACK_RAW"
    wear_at_cut: float = 0.0  # worst tool wear fraction seen while machining this part
    last_machine: str = ""


@dataclass
class Task:
    """One transfer batch of one work order waiting for, or running, one operation."""

    id: int
    wo_id: str
    op_idx: int
    kind: str  # normal | rework | remake
    units: list[Unit]
    created_s: float
    pinned: str | None = None  # machine id an agent moved the job to
    rank: int | None = None  # manual queue position set by an agent, lower runs first
    passed: list[Unit] = field(default_factory=list)
    to_rework: list[Unit] = field(default_factory=list)
    to_scrap: list[Unit] = field(default_factory=list)


@dataclass
class Step:
    kind: str  # setup | tool_change | load | run | unload | maintenance
    started_s: float
    duration_s: float
    gen: int
    operator: str | None = None


@dataclass
class MachineRuntime:
    id: str
    state: str = IDLE
    reason: str = "no_work"
    state_since: float = 0.0
    task: Task | None = None
    unit_i: int = 0
    phase: str | None = None  # None -> loaded -> ran between steps of one unit
    step: Step | None = None
    paused: Step | None = None  # a run interrupted by a breakdown, resumed after repair
    setup_key: tuple[str, str] | None = None
    setup_ready: bool = False
    gen: int = 0
    wear: float = 0.0  # fraction of tool life used
    tool_no: int = 1
    ttf_left_s: float = 0.0  # run seconds until the next natural breakdown
    fail_index: int = 0
    forced_fail_at: float | None = None
    forced_repair_s: float | None = None
    maint: list[tuple[float, float]] = field(default_factory=list)  # (not before, duration)
    operator: str | None = None
    wait_since: float | None = None
    part_count: int = 0
    in_state_s: dict[str, float] = field(default_factory=dict)
    setups: int = 0
    tool_changes: int = 0
    breakdowns: int = 0
    run_cycle_s: float = 0.0  # length of the cycle now running, for spindle sampling
    load_pct: float = 0.0
