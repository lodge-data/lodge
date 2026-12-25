"""Slot bookkeeping for parts resting at a location. Pure Python."""

from __future__ import annotations

from scene.layout import Slot, bench_tote_slots, location_slots

SUPPORT_LOCATIONS = (
    "RACK_RAW",
    "WIP:vmc",
    "OUT:VMC1",
    "OUT:SAW1",
    "OUT:VMC2",
    "WIP:lathe",
    "OUT:LATHE1",
    "WIP:cmm",
    "OUT:CMM1",
    "WIP:deburr",
    "WIP:pack",
    "SCRAP",
    "SHIPPED",
)
BENCH_LOCATIONS = {"OUT:DEBURR1": "DEBURR1"}


def all_location_slots() -> dict[str, list[Slot]]:
    slots = {name: location_slots(name) for name in SUPPORT_LOCATIONS}
    for name, bench in BENCH_LOCATIONS.items():
        slots[name] = bench_tote_slots(bench)
    return slots


class SlotBook:
    """First-free allocation. A location that is full returns None; the caller hides the part and
    the HUD still counts it, so overflow is shown honestly rather than dropped."""

    def __init__(self, slots: dict[str, list[Slot]] | None = None):
        self.slots = slots if slots is not None else all_location_slots()
        self.taken: dict[str, dict[int, str]] = {loc: {} for loc in self.slots}
        self.where: dict[str, tuple[str, int]] = {}

    def knows(self, location: str) -> bool:
        return location in self.slots

    def take(self, location: str, unit: str) -> Slot | None:
        self.release(unit)
        used = self.taken[location]
        for index, slot in enumerate(self.slots[location]):
            if index not in used:
                used[index] = unit
                self.where[unit] = (location, index)
                return slot
        return None

    def release(self, unit: str) -> None:
        loc_index = self.where.pop(unit, None)
        if loc_index is not None:
            self.taken[loc_index[0]].pop(loc_index[1], None)

    def slot_of(self, unit: str) -> Slot | None:
        loc_index = self.where.get(unit)
        return self.slots[loc_index[0]][loc_index[1]] if loc_index else None

    def occupancy(self, location: str) -> tuple[int, int]:
        return len(self.taken[location]), len(self.slots[location])
