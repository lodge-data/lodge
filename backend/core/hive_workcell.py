"""Capability composition for the first Hive physical workcell.

The simulator and eventual hardware use the same plan.  A device contributes
small, explicit capabilities; the coalition is accepted only when those
capabilities cover every operation in the assembly plan.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class Device:
    key: str
    capabilities: frozenset[str]


@dataclass(frozen=True)
class Operation:
    key: str
    capability: str
    part: str | None = None


@dataclass(frozen=True)
class CoalitionPlan:
    devices: tuple[Device, ...]
    operations: tuple[Operation, ...]

    def assignments(self) -> dict[str, str]:
        """Assign each operation to the first capable device, deterministically."""

        assigned: dict[str, str] = {}
        for operation in self.operations:
            provider = next(
                (
                    device
                    for device in self.devices
                    if operation.capability in device.capabilities
                ),
                None,
            )
            if provider is None:
                raise ValueError(
                    f"no device provides {operation.capability!r} "
                    f"for operation {operation.key!r}"
                )
            assigned[operation.key] = provider.key
        return assigned


BOX_PARTS = ("base", "front", "right", "back", "left", "lid")


def box_workcell_plan(devices: Iterable[Device]) -> CoalitionPlan:
    """Build the assembly-first benchmark for a pre-cut six-panel box."""

    operations: list[Operation] = []
    for part in BOX_PARTS:
        operations.extend(
            (
                Operation(f"present-{part}", "present_part", part),
                Operation(f"inspect-{part}", "estimate_part_pose", part),
                Operation(f"pick-{part}", "translate_tool", part),
                Operation(f"orient-{part}", "orient_workpiece", part),
                Operation(f"place-{part}", "rotate_tool", part),
                Operation(f"press-{part}", "press_joint", part),
                Operation(f"verify-force-{part}", "measure_joint_force", part),
                Operation(f"verify-vision-{part}", "verify_geometry", part),
            )
        )
    return CoalitionPlan(tuple(devices), tuple(operations))


DEFAULT_BOX_FLEET = (
    Device("carousel-01", frozenset({"present_part"})),
    Device("overhead-camera-01", frozenset({"estimate_part_pose", "verify_geometry"})),
    Device("gantry-01", frozenset({"translate_tool"})),
    Device("toolhead-01", frozenset({"rotate_tool", "press_joint"})),
    Device("cradle-01", frozenset({"orient_workpiece"})),
    Device("load-cell-01", frozenset({"measure_joint_force"})),
)


__all__ = [
    "BOX_PARTS",
    "DEFAULT_BOX_FLEET",
    "CoalitionPlan",
    "Device",
    "Operation",
    "box_workcell_plan",
]

