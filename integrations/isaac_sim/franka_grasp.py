"""Physical grasp configuration and evidence for the Franka transfer runner."""

from __future__ import annotations

import math
from typing import Any

ROBOT_PATH = "/World/LodgeFranka"
FINGER_PATHS = (f"{ROBOT_PATH}/panda_leftfinger", f"{ROBOT_PATH}/panda_rightfinger")
PHYSICS_POSITION_EPSILON_M = 0.0001


def apply_finger_pad_material(
    stage: Any,
    *,
    static_friction: float = 1.2,
    dynamic_friction: float = 1.0,
) -> dict[str, Any]:
    """Bind a rubber-like physics material to the Franka finger colliders."""
    from pxr import PhysxSchema, UsdPhysics, UsdShade

    material = UsdShade.Material.Define(stage, f"{ROBOT_PATH}/FingerPadPhysicsMaterial")
    physics = UsdPhysics.MaterialAPI.Apply(material.GetPrim())
    physics.CreateStaticFrictionAttr().Set(static_friction)
    physics.CreateDynamicFrictionAttr().Set(dynamic_friction)
    physics.CreateRestitutionAttr().Set(0.0)
    PhysxSchema.PhysxMaterialAPI.Apply(material.GetPrim()).CreateFrictionCombineModeAttr().Set(
        "max"
    )
    bindings = []
    for path in FINGER_PATHS:
        prim = stage.GetPrimAtPath(path)
        if not prim.IsValid():
            raise RuntimeError(f"Franka finger pad root is unavailable: {path}")
        UsdShade.MaterialBindingAPI.Apply(prim).Bind(
            material,
            bindingStrength=UsdShade.Tokens.strongerThanDescendants,
            materialPurpose="physics",
        )
        bindings.append(path)
    return {
        "static_friction": static_friction,
        "dynamic_friction": dynamic_friction,
        "friction_combine_mode": "max",
        "binding_paths": bindings,
    }


def classify_robot_contact(
    first: str,
    second: str,
    *,
    payload_root_path: str,
    grasp_active: bool,
    payload_proximity_allowed: bool = False,
) -> str | None:
    first_robot = first == ROBOT_PATH or first.startswith(f"{ROBOT_PATH}/")
    second_robot = second == ROBOT_PATH or second.startswith(f"{ROBOT_PATH}/")
    if not first_robot and not second_robot:
        return None
    if first_robot and second_robot:
        return "robot_self"
    other = second if first_robot else first
    if other == payload_root_path or other.startswith(f"{payload_root_path}/"):
        if grasp_active:
            return "payload_grasp"
        return "payload_proximity" if payload_proximity_allowed else "premature_payload_contact"
    if other.startswith("/World/ground_plane"):
        return "base_support"
    return "forbidden_environment_contact"


def classify_environment_report(
    contact_points: list[dict[str, Any]], *, minimum_clearance_m: float
) -> str:
    """Distinguish a safe PhysX proximity report from an unsafe contact."""
    if not math.isfinite(minimum_clearance_m) or minimum_clearance_m < 0.0:
        raise ValueError("minimum clearance must be a non-negative finite number")
    if not contact_points:
        return "forbidden_environment_contact"
    for point in contact_points:
        metrics = _contact_point_metrics(point)
        if metrics is None:
            return "forbidden_environment_contact"
        separation, impulse_magnitude = metrics
        if impulse_magnitude > 1e-9 or separation < minimum_clearance_m:
            return "forbidden_environment_contact"
    return "environment_proximity"


def classify_payload_report(
    contact_points: list[dict[str, Any]],
    *,
    grasp_active: bool,
    payload_proximity_allowed: bool = False,
) -> str:
    """Require physical payload contact rather than a speculative contact-offset report."""
    metrics = [_contact_point_metrics(point) for point in contact_points]
    if not metrics or any(item is None for item in metrics):
        if grasp_active:
            return "payload_unresolved_contact"
        return "payload_proximity" if payload_proximity_allowed else "premature_payload_contact"
    physical = any(
        separation <= 0.0 or impulse_magnitude > 1e-9
        for separation, impulse_magnitude in metrics
        if separation is not None
    )
    if physical:
        return "payload_grasp" if grasp_active else "premature_payload_contact"
    return "payload_proximity"


def refine_contact_classification(
    classification: str,
    contact_points: list[dict[str, Any]],
    *,
    grasp_active: bool,
    payload_proximity_allowed: bool = False,
    minimum_clearance_m: float,
) -> str:
    if classification == "forbidden_environment_contact":
        return classify_environment_report(
            contact_points,
            minimum_clearance_m=minimum_clearance_m,
        )
    if classification in {"payload_grasp", "payload_proximity", "premature_payload_contact"}:
        return classify_payload_report(
            contact_points,
            grasp_active=grasp_active,
            payload_proximity_allowed=payload_proximity_allowed,
        )
    return classification


def _contact_point_metrics(point: dict[str, Any]) -> tuple[float, float] | None:
    separation = point.get("separation_m")
    impulse = point.get("impulse")
    if (
        isinstance(separation, bool)
        or not isinstance(separation, (int, float))
        or not math.isfinite(float(separation))
        or not isinstance(impulse, list)
        or len(impulse) != 3
    ):
        return None
    try:
        impulse_components = [float(component) for component in impulse]
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(component) for component in impulse_components):
        return None
    return float(separation), math.sqrt(
        sum(component * component for component in impulse_components)
    )


def contact_diagnostics(
    contacts: list[dict[str, Any]], *, include_samples: bool = False
) -> dict[str, Any]:
    counts: dict[str, int] = {}
    phase_counts: dict[str, int] = {}
    pairs: set[tuple[str, str, str]] = set()
    for contact in contacts:
        classification = str(contact["classification"])
        counts[classification] = counts.get(classification, 0) + 1
        phase = str(contact.get("phase_name", "unknown"))
        phase_key = f"{phase}:{classification}"
        phase_counts[phase_key] = phase_counts.get(phase_key, 0) + 1
        pairs.add((classification, str(contact["first"]), str(contact["second"])))
    result = {
        "counts": counts,
        "phase_counts": phase_counts,
        "pairs": [
            {"classification": classification, "first": first, "second": second}
            for classification, first, second in sorted(pairs)
        ],
    }
    if include_samples:
        result["samples"] = [dict(contact) for contact in contacts]
    return result


def relative_position(first: list[float], second: list[float]) -> list[float]:
    if len(first) != 3 or len(second) != 3:
        raise ValueError("relative positions must be three-dimensional")
    return [first[index] - second[index] for index in range(3)]


def retention_error_m(
    grasp_offset: list[float],
    end_effector_position: list[float],
    payload_position: list[float],
) -> float:
    return math.dist(grasp_offset, relative_position(end_effector_position, payload_position))


def retention_diagnostics(
    grasp_offset: list[float],
    end_effector_pose: tuple[list[float], list[float]],
    payload_position: list[float],
    *,
    tolerance_m: float,
) -> dict[str, Any]:
    current = retained_offset_in_tool_frame(end_effector_pose, payload_position)
    error_m = math.dist(grasp_offset, current)
    return {
        "reference_offset_m": list(grasp_offset),
        "current_offset_m": current,
        "offset_delta_m": [current[index] - grasp_offset[index] for index in range(len(current))],
        "error_m": error_m,
        "tolerance_m": tolerance_m,
        "solver_epsilon_m": PHYSICS_POSITION_EPSILON_M,
        "exceeds_tolerance": retention_exceeds_tolerance(error_m, tolerance_m),
    }


def retention_exceeds_tolerance(error_m: float, tolerance_m: float) -> bool:
    """Keep PhysX solver noise separate from the operation's retention limit."""
    return error_m > tolerance_m + PHYSICS_POSITION_EPSILON_M


def retained_offset_in_tool_frame(
    end_effector_pose: tuple[list[float], list[float]], payload_position: list[float]
) -> list[float]:
    position, orientation_wxyz = end_effector_pose
    world_offset = relative_position(position, payload_position)
    if len(orientation_wxyz) != 4:
        raise ValueError("end-effector orientation must be a WXYZ quaternion")
    norm = math.sqrt(sum(float(component) ** 2 for component in orientation_wxyz))
    if not math.isfinite(norm) or norm <= 1e-9:
        raise ValueError("end-effector orientation must be a finite nonzero quaternion")
    w, x, y, z = (float(component) / norm for component in orientation_wxyz)
    inverse_xyzw = (-x, -y, -z, w)
    qx, qy, qz, qw = inverse_xyzw
    vx, vy, vz = world_offset
    tx, ty, tz = (
        2.0 * (qy * vz - qz * vy),
        2.0 * (qz * vx - qx * vz),
        2.0 * (qx * vy - qy * vx),
    )
    return [
        vx + qw * tx + qy * tz - qz * ty,
        vy + qw * ty + qz * tx - qx * tz,
        vz + qw * tz + qx * ty - qy * tx,
    ]


def physical_grasp_diagnostics(
    stage: Any, robot: Any, payload_position: list[float]
) -> dict[str, Any]:
    """Report finger joint and link positions without inferring grasp success."""
    from isaacsim.core.experimental.prims import RigidPrim
    from pxr import Usd, UsdGeom

    joints = robot.get_dof_positions().numpy()[0]
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
    finger_positions = {}
    finger_bounds = {}
    for path in FINGER_PATHS:
        positions, _orientations = RigidPrim(paths=path).get_world_poses()
        finger_positions[path] = positions.numpy()[0].tolist()
        aligned = bounds.ComputeWorldBound(stage.GetPrimAtPath(path)).ComputeAlignedBox()
        finger_bounds[path] = {
            "minimum_m": list(aligned.GetMin()),
            "maximum_m": list(aligned.GetMax()),
        }
    return {
        "finger_joint_positions": joints[-2:].tolist(),
        "finger_world_positions_m": finger_positions,
        "finger_world_bounds_m": finger_bounds,
        "payload_position_m": payload_position,
    }


def rigid_pose(rigid_prim: Any) -> tuple[list[float], list[float]]:
    positions, orientations_wxyz = rigid_prim.get_world_poses()
    position = [float(value) for value in positions.numpy()[0].tolist()]
    wxyz = [float(value) for value in orientations_wxyz.numpy()[0].tolist()]
    return position, [wxyz[1], wxyz[2], wxyz[3], wxyz[0]]


def physical_grasp_state(stage: Any, robot: Any, payload_rigid: Any) -> dict[str, Any]:
    return physical_grasp_diagnostics(stage, robot, rigid_pose(payload_rigid)[0])


__all__ = [
    "ROBOT_PATH",
    "apply_finger_pad_material",
    "classify_environment_report",
    "classify_payload_report",
    "classify_robot_contact",
    "contact_diagnostics",
    "physical_grasp_diagnostics",
    "physical_grasp_state",
    "relative_position",
    "refine_contact_classification",
    "retention_diagnostics",
    "retention_error_m",
    "retention_exceeds_tolerance",
    "retained_offset_in_tool_frame",
    "rigid_pose",
]
