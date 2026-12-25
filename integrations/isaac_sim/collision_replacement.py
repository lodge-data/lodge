"""Preserve rigid-body topology while replacing an imported collider at runtime."""

from __future__ import annotations

from typing import Any

DISABLE_AFTER_INIT_ATTR = "lodge:disableCollisionAfterPhysicsInit"
DISABLE_BEFORE_ACTUATION_ATTR = "lodge:disableCollisionBeforeActuation"
ENABLE_BODY_AFTER_INIT_ATTR = "lodge:enableRigidBodyAfterPhysicsInit"
REPLACEMENT_ROOT_ATTR = "lodge:replacementCollisionRoot"


def mark_collision_replacement(source: Any, replacement_root: str) -> None:
    from pxr import Sdf, UsdPhysics

    source.CreateAttribute(DISABLE_AFTER_INIT_ATTR, Sdf.ValueTypeNames.Bool, custom=True).Set(True)
    source.CreateAttribute(REPLACEMENT_ROOT_ATTR, Sdf.ValueTypeNames.String, custom=True).Set(
        replacement_root
    )
    UsdPhysics.CollisionAPI(source).CreateCollisionEnabledAttr(False)


def suspend_rigid_body_during_collision_replacement(body: Any) -> None:
    from pxr import Sdf, UsdPhysics

    if not body.HasAPI(UsdPhysics.RigidBodyAPI):
        raise RuntimeError(f"collision replacement exclusion is not a rigid body: {body.GetPath()}")
    body.CreateAttribute(
        ENABLE_BODY_AFTER_INIT_ATTR, Sdf.ValueTypeNames.Bool, custom=True
    ).Set(True)


def mark_pre_actuation_occlusion(source: Any) -> None:
    from pxr import Sdf, UsdPhysics

    source.CreateAttribute(
        DISABLE_BEFORE_ACTUATION_ATTR, Sdf.ValueTypeNames.Bool, custom=True
    ).Set(True)
    UsdPhysics.CollisionAPI(source).CreateCollisionEnabledAttr(True)


def _marked_sources(stage: Any) -> list[tuple[Any, str]]:
    marked = []
    for prim in stage.Traverse():
        if prim.GetAttribute(DISABLE_AFTER_INIT_ATTR).Get() is not True:
            continue
        replacement_root = prim.GetAttribute(REPLACEMENT_ROOT_ATTR).Get()
        if not isinstance(replacement_root, str) or not replacement_root:
            raise RuntimeError(f"collision replacement metadata is incomplete: {prim.GetPath()}")
        if not stage.GetPrimAtPath(replacement_root).IsValid():
            raise RuntimeError(f"collision replacement root is missing: {replacement_root}")
        marked.append((prim, replacement_root))
    return marked


def arm_collision_replacements(stage: Any) -> list[str]:
    """Enable source shapes so PhysX can reconstruct their authored rigid-body graph."""

    from pxr import UsdGeom, UsdPhysics

    paths = []
    for prim, _replacement_root in _marked_sources(stage):
        if prim.IsA(UsdGeom.Mesh):
            UsdPhysics.MeshCollisionAPI(prim).CreateApproximationAttr("convexHull")
        UsdPhysics.CollisionAPI(prim).CreateCollisionEnabledAttr(True)
        paths.append(str(prim.GetPath()))
    for prim in stage.Traverse():
        if prim.GetAttribute(ENABLE_BODY_AFTER_INIT_ATTR).Get() is True:
            UsdPhysics.RigidBodyAPI(prim).CreateRigidBodyEnabledAttr(False)
    return paths


def activate_collision_replacements(stage: Any) -> list[str]:
    """Disable source shapes after physics initialization, leaving replacements active."""

    from pxr import UsdPhysics

    paths = []
    for prim, _replacement_root in _marked_sources(stage):
        UsdPhysics.CollisionAPI(prim).CreateCollisionEnabledAttr(False)
        paths.append(str(prim.GetPath()))
    for prim in stage.Traverse():
        if prim.GetAttribute(ENABLE_BODY_AFTER_INIT_ATTR).Get() is True:
            UsdPhysics.RigidBodyAPI(prim).CreateRigidBodyEnabledAttr(True)
    return paths


def disable_pre_actuation_occlusion(stage: Any) -> list[str]:
    from pxr import UsdPhysics

    paths = []
    for prim in stage.Traverse():
        if prim.GetAttribute(DISABLE_BEFORE_ACTUATION_ATTR).Get() is True:
            UsdPhysics.CollisionAPI(prim).CreateCollisionEnabledAttr(False)
            paths.append(str(prim.GetPath()))
    return paths


__all__ = [
    "activate_collision_replacements",
    "arm_collision_replacements",
    "disable_pre_actuation_occlusion",
    "mark_collision_replacement",
    "mark_pre_actuation_occlusion",
    "suspend_rigid_body_during_collision_replacement",
]
