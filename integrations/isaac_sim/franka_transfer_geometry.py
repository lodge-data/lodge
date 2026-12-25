"""Derive axis-neutral Franka transfer targets from ontology-bound geometry."""

from __future__ import annotations

from typing import Any

try:
    from .franka_bound_transfer_contract import require_reachable
except ImportError:
    from franka_bound_transfer_contract import require_reachable


def resolve_transfer_geometry(
    *,
    command: Any,
    base_position: list[float],
    payload_belief: list[float],
    payload_dimensions: list[float],
    destination_position: list[float],
    destination_dimensions: list[float],
) -> dict[str, Any]:
    delivery = [
        destination_position[0],
        destination_position[1],
        destination_position[2] + destination_dimensions[2] / 2 + payload_dimensions[2] / 2,
    ]
    retreat = [
        base_position[index] + command.retreat_staging_offset_m[index] for index in range(3)
    ]
    orientation = [
        base_position[index] + command.orientation_staging_offset_m[index] for index in range(3)
    ]
    grasp = [payload_belief[index] + command.grasp_offset_m[index] for index in range(3)]
    pregrasp = [
        grasp[index] + command.approach_direction[index] * command.approach_distance_m
        for index in range(3)
    ]
    source_clearance = command.source_clearance_offset_m
    delivery_clearance = command.delivery_clearance_offset_m
    entry = command.grasp_entry_offset_m
    post_grasp = command.post_grasp_offset_m
    reachability = require_reachable(
        base=base_position,
        targets={
            "retreat_staging": retreat,
            "orientation_staging": orientation,
            "stage_exterior_clearance": [
                pregrasp[index] + entry[index] + source_clearance[index]
                for index in range(3)
            ],
            "move_to_pregrasp": [pregrasp[index] + entry[index] for index in range(3)],
            "align_to_grasp": [grasp[index] + entry[index] for index in range(3)],
            "grasp": grasp,
            "post_grasp": [grasp[index] + post_grasp[index] for index in range(3)],
            "withdraw_from_source": [
                pregrasp[index] + post_grasp[index] for index in range(3)
            ],
            "exit_to_clearance": [
                pregrasp[index] + source_clearance[index] for index in range(3)
            ],
            "delivery_clearance": [
                delivery[index] + delivery_clearance[index] for index in range(3)
            ],
            "delivery": delivery,
        },
        maximum_reach_m=command.maximum_reach_m,
    )
    return {
        "delivery": delivery,
        "orientation_staging": orientation,
        "reachability": reachability,
        "retreat_staging": retreat,
    }


__all__ = ["resolve_transfer_geometry"]
