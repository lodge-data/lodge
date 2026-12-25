"""Simulator-neutral validation for ontology-bound articulation commands."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

ARTICULATION_ROLE = "articulation"
PHYSICS_SCENE_INPUT = "physics_scene.usda"
ENTITY_ID_ATTRIBUTE = "lodge:entityId"
SUPPORTED_JOINT_TYPES = frozenset({"PhysicsPrismaticJoint", "PhysicsRevoluteJoint"})
SUPPORTED_AXES = frozenset({"X", "Y", "Z"})


@dataclass(frozen=True)
class JointCandidate:
    prim_path: str
    type_name: str
    axis: str
    lower_limit: float
    upper_limit: float
    body1_path: str


@dataclass(frozen=True)
class JointCommand:
    joint_type: str
    axis: str
    ordinal: int
    target_position: float


@dataclass(frozen=True)
class ArticulationCommand:
    entity_id: str
    joint_type: str
    axis: str
    ordinal: int
    target_position: float
    additional_joints: tuple[JointCommand, ...]
    stiffness: float
    damping: float
    max_force: float
    settle_frames: int
    observation_frames: int
    emit_continued_stage: bool


def layer_asset_dependencies(layer: Any) -> set[str]:
    """Return meaningful USD dependencies, excluding its empty sentinel value."""

    dependencies = (
        *layer.GetCompositionAssetDependencies(),
        *layer.GetExternalAssetDependencies(),
    )
    return {normalized for dependency in dependencies if (normalized := str(dependency).strip())}


def parse_articulation_command(request: dict[str, Any]) -> ArticulationCommand:
    """Read one bounded command from ordinary external-task roles and parameters."""

    if request.get("protocol_version") != "lodge.external-task.v1":
        raise ValueError("unsupported Lodge external-task protocol")
    if request.get("task_type") != "isaac.articulation.command.v1":
        raise ValueError("articulation runner received an unsupported task type")
    roles = request.get("roles")
    members = roles.get(ARTICULATION_ROLE) if isinstance(roles, dict) else None
    if not isinstance(members, list) or len(members) != 1 or not isinstance(members[0], dict):
        raise ValueError("articulation command requires exactly one articulation role entity")
    entity_id = members[0].get("entity_id")
    if not isinstance(entity_id, str) or not entity_id:
        raise ValueError("articulation role entity has no identity")

    parameters = request.get("parameters")
    if not isinstance(parameters, dict):
        raise ValueError("articulation command parameters must be an object")
    joint_type = parameters.get("joint_type")
    if joint_type not in SUPPORTED_JOINT_TYPES:
        raise ValueError("joint_type must select a supported movable joint type")
    axis = parameters.get("joint_axis")
    if axis not in SUPPORTED_AXES:
        raise ValueError("joint_axis must be X, Y, or Z")
    ordinal = _integer(
        parameters.get("joint_ordinal", 0),
        label="joint_ordinal",
        minimum=0,
        maximum=31,
    )
    additional = parameters.get("additional_joint_commands", [])
    if not isinstance(additional, list) or len(additional) > 7:
        raise ValueError("additional_joint_commands must be an array with at most 7 items")
    additional_joints = tuple(
        _parse_joint_command(value, label=f"additional_joint_commands[{index}]")
        for index, value in enumerate(additional)
    )
    selectors = [(joint_type, axis, ordinal), *(
        (joint.joint_type, joint.axis, joint.ordinal) for joint in additional_joints
    )]
    if len(selectors) != len(set(selectors)):
        raise ValueError("articulation command contains duplicate joint selectors")
    return ArticulationCommand(
        entity_id=entity_id,
        joint_type=joint_type,
        axis=axis,
        ordinal=ordinal,
        target_position=_number(
            parameters.get("target_position"),
            label="target_position",
            minimum=-10_000.0,
            maximum=10_000.0,
        ),
        additional_joints=additional_joints,
        stiffness=_number(
            parameters.get("drive_stiffness", 10_000.0),
            label="drive_stiffness",
            minimum=0.0,
            maximum=1_000_000.0,
        ),
        damping=_number(
            parameters.get("drive_damping", 1_000.0),
            label="drive_damping",
            minimum=0.0,
            maximum=1_000_000.0,
        ),
        max_force=_number(
            parameters.get("drive_max_force", 1_000.0),
            label="drive_max_force",
            minimum=0.001,
            maximum=1_000_000.0,
        ),
        settle_frames=_integer(
            parameters.get("settle_frames", 240),
            label="settle_frames",
            minimum=1,
            maximum=3_600,
        ),
        observation_frames=_integer(
            parameters.get("observation_frames", 0),
            label="observation_frames",
            minimum=0,
            maximum=3_600,
        ),
        emit_continued_stage=_boolean(
            parameters.get("emit_continued_stage", False),
            label="emit_continued_stage",
        ),
    )


def select_joint(
    candidates: Iterable[JointCandidate], command: ArticulationCommand | JointCommand
) -> JointCandidate:
    """Select deterministically within the entity, then enforce its authored limits."""

    matches = sorted(
        (
            candidate
            for candidate in candidates
            if candidate.type_name == command.joint_type and candidate.axis == command.axis
        ),
        key=lambda candidate: candidate.prim_path,
    )
    if command.ordinal >= len(matches):
        raise ValueError("joint selector did not resolve within the articulation entity")
    selected = matches[command.ordinal]
    if not selected.lower_limit <= command.target_position <= selected.upper_limit:
        raise ValueError("target_position is outside the selected joint's authored limits")
    if not selected.body1_path:
        raise ValueError("selected joint has no movable body")
    return selected


def _parse_joint_command(value: object, *, label: str) -> JointCommand:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    joint_type = value.get("joint_type")
    if joint_type not in SUPPORTED_JOINT_TYPES:
        raise ValueError(f"{label}.joint_type must select a supported movable joint type")
    axis = value.get("joint_axis")
    if axis not in SUPPORTED_AXES:
        raise ValueError(f"{label}.joint_axis must be X, Y, or Z")
    return JointCommand(
        joint_type=joint_type,
        axis=axis,
        ordinal=_integer(
            value.get("joint_ordinal", 0),
            label=f"{label}.joint_ordinal",
            minimum=0,
            maximum=31,
        ),
        target_position=_number(
            value.get("target_position"),
            label=f"{label}.target_position",
            minimum=-10_000.0,
            maximum=10_000.0,
        ),
    )


def validate_composition_closed_usda(path: Path) -> None:
    """Reject non-USDA content and every external asset-path token before USD opens it."""

    with path.open("rb") as source:
        header = source.read(16)
        if not header.startswith(b"#usda "):
            raise ValueError("physics scene must use inspectable USDA encoding")
        if b"@" in header:
            raise ValueError("physics scene must not contain external asset paths")
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            if b"@" in chunk:
                raise ValueError("physics scene must not contain external asset paths")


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


def _integer(value: object, *, label: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer between {minimum} and {maximum}")
    return value


def _boolean(value: object, *, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{label} must be a boolean")
    return value


__all__ = [
    "ARTICULATION_ROLE",
    "ENTITY_ID_ATTRIBUTE",
    "PHYSICS_SCENE_INPUT",
    "ArticulationCommand",
    "JointCandidate",
    "JointCommand",
    "layer_asset_dependencies",
    "parse_articulation_command",
    "select_joint",
    "validate_composition_closed_usda",
]
