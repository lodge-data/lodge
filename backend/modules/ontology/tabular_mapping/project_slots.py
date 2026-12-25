"""How many materializations one project may run at once, and of what size.

Each project keeps ``materialization_project_admission_concurrency`` regular
slots and ``materialization_small_run_lanes`` lanes only small runs (at most
``materialization_small_run_rows`` source rows) may take. Admission
(``writer_admission``) and the queue's start estimates (``queue_estimates``)
both decide slots here, so what the queue predicts is what admission does.
"""

from __future__ import annotations

from collections.abc import Sequence


def project_admission_concurrency() -> int:
    """How many materializations of ONE project may run concurrently when
    they target distinct, dependency-unrelated datatables. Settings-driven
    (deployments size it to their database); 1 restores strict serialization.
    """

    from backend.config import settings

    return max(1, int(settings.materialization_project_admission_concurrency))


def small_run_rows() -> int:
    """The most source rows a materialization may have to use the small lane."""

    from backend.config import settings

    return max(0, int(settings.materialization_small_run_rows))


def small_run_lanes() -> int:
    from backend.config import settings

    return max(0, int(settings.materialization_small_run_lanes))


def small_lane_enabled() -> bool:
    """Whether projects keep small lanes at all (both settings above zero)."""

    return small_run_rows() > 0 and small_run_lanes() > 0


def is_small_run(rows_total: int) -> bool:
    """Whether a run of ``rows_total`` source rows may take a small lane.

    ``rows_total`` is the datatable's row count at enqueue; 0 also means the
    count was not known yet, so such a run is treated as large rather than
    risk a big load running beside the regular slot.
    """

    return small_lane_enabled() and 0 < rows_total <= small_run_rows()


def regular_slots_used(live_rows_totals: Sequence[int]) -> int:
    """How many of the project's regular slots ``live_rows_totals`` occupy.

    Small runs fill the small lanes first; only small runs beyond the lanes
    take regular slots.
    """

    live_small = sum(1 for total in live_rows_totals if is_small_run(total))
    lanes = small_run_lanes() if small_lane_enabled() else 0
    return len(live_rows_totals) - live_small + max(0, live_small - lanes)


def project_slot_free(rows_total: int, live_rows_totals: Sequence[int]) -> bool:
    """Whether a run of ``rows_total`` rows fits beside the project's live runs.

    Each project keeps ``materialization_project_admission_concurrency``
    regular slots and ``materialization_small_run_lanes`` lanes only small
    runs may take, so an 86-row load does not wait hours behind a 47,000-row
    one. A large run needs a free regular slot. A small run needs any free
    slot. Small runs are cheap in memory, which is what the concurrency
    protects.
    """

    concurrency = project_admission_concurrency()
    if not is_small_run(rows_total):
        return regular_slots_used(live_rows_totals) < concurrency
    lanes = small_run_lanes() if small_lane_enabled() else 0
    return len(live_rows_totals) < concurrency + lanes


def would_take_regular_slot(rows_total: int, live_rows_totals: Sequence[int]) -> bool:
    """Whether a run admitted now would occupy a regular slot, not a lane."""

    if not is_small_run(rows_total):
        return True
    live_small = sum(1 for total in live_rows_totals if is_small_run(total))
    return live_small >= small_run_lanes()


__all__ = [
    "is_small_run",
    "project_admission_concurrency",
    "project_slot_free",
    "regular_slots_used",
    "small_lane_enabled",
    "small_run_lanes",
    "small_run_rows",
    "would_take_regular_slot",
]
