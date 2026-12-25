from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from integrations.isaac_sim.acceptance_world_inputs import (
    ENVIRONMENT_ID,
    MESH_ENVIRONMENT_ID,
    stage_acceptance_world_inputs,
)
from integrations.isaac_sim.validate_runtime import acceptance_request
from integrations.isaac_sim.world_scene import materialize_world_scene
from integrations.isaac_sim.world_scene_stage import (
    _asset_unit_scale,
    _asset_up_axis_rotation_x_degrees,
    _prepare_cache_directory,
)
from integrations.isaac_sim.world_scene_stage_plan import build_stage_plan


def _scene(tmp_path: Path) -> tuple[dict, Path]:
    request = acceptance_request()
    stage_acceptance_world_inputs(tmp_path, request)
    request_path = tmp_path / "request.json"
    request_path.write_text(json.dumps(request), encoding="utf-8")
    return materialize_world_scene(request_path), tmp_path / "world"


def test_stage_plan_instantiates_complete_non_role_environment(tmp_path: Path) -> None:
    scene, world_root = _scene(tmp_path)
    role_ids = {entity_id for members in scene["roles"].values() for entity_id in members}

    plan = build_stage_plan(scene, world_root=world_root, excluded_entity_ids=role_ids)

    assert Path(plan["site_model"]["asset"]["path"]).is_file()
    assert plan["site_model"]["prim_path"] == "/World/LodgeWorld/ObservedSiteModel"
    entities = {entity["entity_id"]: entity for entity in plan["entities"]}
    assert set(entities) == {ENVIRONMENT_ID, MESH_ENVIRONMENT_ID}
    assert entities[ENVIRONMENT_ID]["geometry"] == {
        "kind": "box",
        "dimensions_m": [0.2, 0.2, 0.3],
    }
    assert entities[MESH_ENVIRONMENT_ID]["geometry"]["kind"] == "glb"
    assert Path(entities[MESH_ENVIRONMENT_ID]["geometry"]["asset"]["path"]).is_file()
    assert {item["reason"] for item in plan["skipped_entities"]} == {
        "facility_root",
        "task_role",
    }


def test_stage_plan_applies_only_explicit_evaluator_overrides(tmp_path: Path) -> None:
    scene, world_root = _scene(tmp_path)
    plan = build_stage_plan(
        scene,
        world_root=world_root,
        excluded_entity_ids=set(),
        entity_overrides={
            ENVIRONMENT_ID: {
                "position_m": [4.0, 3.0, 2.0],
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "dimensions_m": [0.5, 0.4, 0.3],
            }
        },
    )
    entities = {entity["entity_id"]: entity for entity in plan["entities"]}

    assert entities[ENVIRONMENT_ID]["position_m"] == [4.0, 3.0, 2.0]
    assert entities[ENVIRONMENT_ID]["geometry"]["dimensions_m"] == [0.5, 0.4, 0.3]
    assert entities[MESH_ENVIRONMENT_ID]["position_m"] != [4.0, 3.0, 2.0]

    with pytest.raises(ValueError, match="did not resolve"):
        build_stage_plan(
            scene,
            world_root=world_root,
            excluded_entity_ids=set(),
            entity_overrides={str(uuid.uuid4()): {"position_m": [0.0, 0.0, 0.0]}},
        )


def test_stage_plan_rejects_unavailable_or_unsupported_assets(tmp_path: Path) -> None:
    scene, world_root = _scene(tmp_path)
    scene["site_model"]["source_format"] = "zip"
    with pytest.raises(ValueError, match="requires a GLB"):
        build_stage_plan(scene, world_root=world_root, excluded_entity_ids=set())

    scene["site_model"]["source_format"] = "glb"
    scene["site_model"]["source_path"] = "../outside.glb"
    with pytest.raises(ValueError, match="unsafe"):
        build_stage_plan(scene, world_root=world_root, excluded_entity_ids=set())


def test_usd_cache_rejects_a_symlink_outside_the_task(tmp_path: Path) -> None:
    world_root = tmp_path / "world"
    outside = tmp_path / "outside"
    world_root.mkdir()
    outside.mkdir()
    cache_dir = world_root / "usd"
    cache_dir.symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="cache directory is unsafe"):
        _prepare_cache_directory(cache_dir, world_root=world_root)


def test_converted_asset_units_are_normalized_to_the_active_stage() -> None:
    asset_stage = object()
    target_stage = object()

    class _Usd:
        class Stage:
            @staticmethod
            def Open(path: str):
                assert path == "/verified/asset.usd"
                return asset_stage

    class _UsdGeom:
        @staticmethod
        def GetStageMetersPerUnit(stage) -> float:
            return 0.01 if stage is asset_stage else 1.0

    assert _asset_unit_scale(
        "/verified/asset.usd",
        target_stage=target_stage,
        usd=_Usd,
        usd_geom=_UsdGeom,
    ) == pytest.approx(0.01)


def test_converted_gltf_y_up_asset_is_rotated_into_z_up_stage() -> None:
    asset_stage = object()
    target_stage = object()

    class _Usd:
        class Stage:
            @staticmethod
            def Open(path: str):
                assert path == "/verified/asset.usd"
                return asset_stage

    class _Tokens:
        y = "Y"
        z = "Z"

    class _UsdGeom:
        Tokens = _Tokens

        @staticmethod
        def GetStageUpAxis(stage) -> str:
            return "Y" if stage is asset_stage else "Z"

    assert _asset_up_axis_rotation_x_degrees(
        "/verified/asset.usd",
        target_stage=target_stage,
        usd=_Usd,
        usd_geom=_UsdGeom,
    ) == pytest.approx(90.0)
