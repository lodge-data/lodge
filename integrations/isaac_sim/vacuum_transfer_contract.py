"""Validation for a bounded vacuum-tool transfer in a closed physics stage."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

VACUUM_TASK_TYPE = "isaac.vacuum.transfer.v1"


@dataclass(frozen=True)
class VacuumTransferCommand:
    tool_entity_id: str
    payload_entity_id: str
    destination_entity_id: str
    articulation_settle_frames: int
    approach_frames: int
    transfer_frames: int
    release_settle_frames: int
    belief_tolerance_m: float
    delivery_tolerance_m: float


def parse_vacuum_transfer(request: dict[str, Any]) -> VacuumTransferCommand:
    if request.get("protocol_version") != "lodge.external-task.v1":
        raise ValueError("unsupported Lodge external-task protocol")
    if request.get("task_type") != VACUUM_TASK_TYPE:
        raise ValueError("vacuum runner received an unsupported task type")
    roles = request.get("roles")
    if not isinstance(roles, dict):
        raise ValueError("vacuum transfer roles must be an object")
    parameters = request.get("parameters")
    if not isinstance(parameters, dict):
        raise ValueError("vacuum transfer parameters must be an object")
    return VacuumTransferCommand(
        tool_entity_id=_single_role_id(roles, "vacuum_tool"),
        payload_entity_id=_single_role_id(roles, "payload"),
        destination_entity_id=_single_role_id(roles, "destination"),
        articulation_settle_frames=_integer(
            parameters.get("articulation_settle_frames", 300),
            label="articulation_settle_frames",
            minimum=0,
            maximum=3_600,
        ),
        approach_frames=_integer(
            parameters.get("approach_frames", 120),
            label="approach_frames",
            minimum=1,
            maximum=3_600,
        ),
        transfer_frames=_integer(
            parameters.get("transfer_frames", 180),
            label="transfer_frames",
            minimum=1,
            maximum=3_600,
        ),
        release_settle_frames=_integer(
            parameters.get("release_settle_frames", 90),
            label="release_settle_frames",
            minimum=1,
            maximum=3_600,
        ),
        belief_tolerance_m=_number(
            parameters.get("belief_tolerance_m", 0.1),
            label="belief_tolerance_m",
            minimum=0.001,
            maximum=2.0,
        ),
        delivery_tolerance_m=_number(
            parameters.get("delivery_tolerance_m", 0.08),
            label="delivery_tolerance_m",
            minimum=0.001,
            maximum=2.0,
        ),
    )


def _single_role_id(roles: dict[str, Any], name: str) -> str:
    members = roles.get(name)
    if not isinstance(members, list) or len(members) != 1 or not isinstance(members[0], dict):
        raise ValueError(f"vacuum transfer requires exactly one {name} role entity")
    entity_id = members[0].get("entity_id")
    if not isinstance(entity_id, str) or not entity_id:
        raise ValueError(f"vacuum transfer {name} role has no identity")
    return entity_id


def _integer(value: object, *, label: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer between {minimum} and {maximum}")
    return value


def _number(value: object, *, label: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a number") from exc
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ValueError(f"{label} must be between {minimum:g} and {maximum:g}")
    return number


__all__ = ["VACUUM_TASK_TYPE", "VacuumTransferCommand", "parse_vacuum_transfer"]
