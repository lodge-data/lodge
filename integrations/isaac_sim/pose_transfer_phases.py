"""Shared semantic phase plan for interchangeable manipulation executors."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TransferPhase:
    name: str
    position: Any | None = None
    gripper: str | None = None
    orientation_required: bool = True
    hold_entry_position: bool = False


def build_transfer_phases(
    *,
    pickup: Any,
    delivery: Any,
    retreat_staging: Any,
    orientation_staging: Any,
    approach: Any,
    source_clearance: Any,
    delivery_clearance: Any,
    grasp_entry: Any,
    post_grasp: Any,
    insertion_waypoint_count: int = 1,
    delivery_waypoint_count: int = 1,
) -> list[TransferPhase]:
    if not isinstance(insertion_waypoint_count, int) or not 1 <= insertion_waypoint_count <= 20:
        raise ValueError("insertion waypoint count must be between 1 and 20")
    if not isinstance(delivery_waypoint_count, int) or not 1 <= delivery_waypoint_count <= 20:
        raise ValueError("delivery waypoint count must be between 1 and 20")
    pickup_exterior = pickup + approach
    grasp_entry_position = pickup + grasp_entry
    grasp_entry_exterior = pickup_exterior + grasp_entry
    delivery_clearance_position = delivery + delivery_clearance
    insertion_phases = [
        TransferPhase(
            (
                "insert_to_grasp_entry"
                if index == insertion_waypoint_count
                else f"advance_to_grasp_entry_{index}_of_{insertion_waypoint_count}"
            ),
            grasp_entry_exterior
            + (grasp_entry_position - grasp_entry_exterior) * (index / insertion_waypoint_count),
        )
        for index in range(1, insertion_waypoint_count + 1)
    ]
    delivery_phases = [
        TransferPhase(
            (
                "move_to_delivery"
                if index == delivery_waypoint_count
                else f"advance_to_delivery_{index}_of_{delivery_waypoint_count}"
            ),
            delivery_clearance_position
            + (delivery - delivery_clearance_position) * (index / delivery_waypoint_count),
        )
        for index in range(1, delivery_waypoint_count + 1)
    ]
    return [
        TransferPhase(
            "move_to_retreat_staging",
            retreat_staging,
            orientation_required=False,
        ),
        TransferPhase(
            "move_to_orientation_staging",
            orientation_staging,
            orientation_required=False,
        ),
        TransferPhase(
            "orient_at_staging",
            orientation_staging,
        ),
        TransferPhase(
            "stage_exterior_clearance",
            grasp_entry_exterior + source_clearance,
            orientation_required=False,
        ),
        TransferPhase("move_to_pregrasp", grasp_entry_exterior),
        *insertion_phases,
        TransferPhase("align_to_grasp", pickup),
        TransferPhase("close_gripper", gripper="close"),
        TransferPhase("move_to_post_grasp", pickup + post_grasp),
        TransferPhase("withdraw_from_source", pickup_exterior + post_grasp),
        TransferPhase("move_to_transfer_clearance", pickup_exterior + source_clearance),
        TransferPhase("move_to_delivery_clearance", delivery_clearance_position),
        *delivery_phases,
        TransferPhase("open_gripper", gripper="open"),
        TransferPhase("retreat_from_destination", delivery_clearance_position),
    ]


def phase_index(phases: list[TransferPhase], name: str) -> int:
    matches = [index for index, phase in enumerate(phases) if phase.name == name]
    if len(matches) != 1:
        raise RuntimeError(f"transfer plan requires exactly one {name!r} phase")
    return matches[0]


__all__ = ["TransferPhase", "build_transfer_phases", "phase_index"]
