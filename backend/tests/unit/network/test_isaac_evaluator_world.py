from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path

import pytest

from integrations.isaac_sim import evaluator_world

ROOT_ID = "11111111-1111-4111-8111-111111111111"
OBSERVER_ID = "22222222-2222-4222-8222-222222222222"
TARGET_ID = "33333333-3333-4333-8333-333333333333"


def _scene() -> dict:
    return {
        "root_frame_entity_id": ROOT_ID,
        "entities": [
            {
                "id": ROOT_ID,
                "geometry": {"kind": "site_model"},
                "frame": {"position_m": [0.0, 0.0, 0.0]},
            },
            {
                "id": OBSERVER_ID,
                "geometry": {"kind": "box", "dimensions_m": [0.2, 0.2, 0.2]},
                "frame": {"position_m": [0.0, 0.0, 0.0]},
            },
            {
                "id": TARGET_ID,
                "geometry": {"kind": "box", "dimensions_m": [0.2, 0.2, 0.2]},
                "frame": {"position_m": [1.0, 0.0, 0.0]},
            },
        ],
    }


def _manifest(entity_id: str = TARGET_ID) -> dict:
    return {
        "entities": [
            {
                "dimensions_m": [0.4, 0.3, 0.2],
                "entity_id": entity_id,
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "position_m": [2.0, -0.5, 0.1],
            }
        ],
        "identity_assumption": "externally_resolvable",
        "schema": evaluator_world.SCHEMA,
        "world_id": "hidden-room-a",
    }


def _configure(monkeypatch, tmp_path: Path, payload: dict) -> tuple[Path, bytes]:
    content = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    path = tmp_path / "evaluator-world.json"
    path.write_bytes(content)
    monkeypatch.setenv("LODGE_ISAAC_EVALUATOR_WORLD", str(path))
    monkeypatch.setenv("LODGE_ISAAC_EVALUATOR_WORLD_SHA256", hashlib.sha256(content).hexdigest())
    return path, content


def test_deployment_world_overrides_physics_without_entering_belief(monkeypatch, tmp_path) -> None:
    scene = _scene()
    original_scene = json.loads(json.dumps(scene))
    _path, content = _configure(monkeypatch, tmp_path, _manifest())
    captured: dict = {}

    def instantiate(_stage, supplied_scene, **kwargs):
        captured.update(kwargs)
        assert supplied_scene == original_scene
        return {"instantiated_entities": [{"entity_id": TARGET_ID}]}

    monkeypatch.setattr(evaluator_world, "instantiate_world_scene", instantiate)

    result = evaluator_world.instantiate_physical_world(
        object(),
        scene,
        request_path=tmp_path / "request.json",
        excluded_entity_ids={OBSERVER_ID},
        app_utils=object(),
        simulation_app=object(),
    )

    assert scene == original_scene
    assert captured["entity_overrides"] == {
        TARGET_ID: {
            "position_m": [2.0, -0.5, 0.1],
            "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
            "dimensions_m": [0.4, 0.3, 0.2],
        }
    }
    assert result["evaluator_world"] == {
        "world_id": "hidden-room-a",
        "sha256": hashlib.sha256(content).hexdigest(),
        "entity_override_count": 1,
        "applied_entity_override_count": 1,
        "identity_assumption": "externally_resolvable",
    }


def test_excluded_role_override_is_available_only_to_its_physical_owner(
    monkeypatch, tmp_path
) -> None:
    _configure(monkeypatch, tmp_path, _manifest(OBSERVER_ID))
    captured: dict = {}
    monkeypatch.setattr(
        evaluator_world,
        "instantiate_world_scene",
        lambda *_args, **kwargs: captured.update(kwargs) or {},
    )

    result = evaluator_world.instantiate_physical_world(
        object(),
        _scene(),
        request_path=tmp_path / "request.json",
        excluded_entity_ids={OBSERVER_ID},
        app_utils=object(),
        simulation_app=object(),
    )

    assert captured["entity_overrides"] == {}
    assert result["evaluator_world"]["entity_override_count"] == 1
    assert result["evaluator_world"]["applied_entity_override_count"] == 0
    assert evaluator_world.evaluator_entity_override(_scene(), OBSERVER_ID) == {
        "position_m": [2.0, -0.5, 0.1],
        "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
        "dimensions_m": [0.4, 0.3, 0.2],
    }


def test_no_evaluator_configuration_preserves_belief_world(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("LODGE_ISAAC_EVALUATOR_WORLD", raising=False)
    monkeypatch.delenv("LODGE_ISAAC_EVALUATOR_WORLD_SHA256", raising=False)
    captured: dict = {}

    def instantiate(_stage, _scene, **kwargs):
        captured.update(kwargs)
        return {}

    monkeypatch.setattr(evaluator_world, "instantiate_world_scene", instantiate)

    result = evaluator_world.instantiate_physical_world(
        object(),
        _scene(),
        request_path=tmp_path / "request.json",
        excluded_entity_ids={OBSERVER_ID},
        app_utils=object(),
        simulation_app=object(),
    )

    assert captured["entity_overrides"] is None
    assert result["evaluator_world"] is None


@pytest.mark.parametrize(
    ("payload", "excluded", "message"),
    [
        (_manifest(str(uuid.uuid4())), {OBSERVER_ID}, "outside the observable belief"),
        (
            {**_manifest(), "identity_assumption": "semantic_oracle"},
            {OBSERVER_ID},
            "externally resolvable",
        ),
    ],
)
def test_evaluator_world_rejects_oracle_or_unscoped_identity(
    monkeypatch, tmp_path, payload, excluded, message
) -> None:
    _configure(monkeypatch, tmp_path, payload)

    with pytest.raises(ValueError, match=message):
        evaluator_world.instantiate_physical_world(
            object(),
            _scene(),
            request_path=tmp_path / "request.json",
            excluded_entity_ids=excluded,
            app_utils=object(),
            simulation_app=object(),
        )


def test_evaluator_world_requires_exact_deployment_hash(monkeypatch, tmp_path) -> None:
    _configure(monkeypatch, tmp_path, _manifest())
    monkeypatch.setenv("LODGE_ISAAC_EVALUATOR_WORLD_SHA256", "0" * 64)

    with pytest.raises(ValueError, match="hash does not match"):
        evaluator_world.instantiate_physical_world(
            object(),
            _scene(),
            request_path=tmp_path / "request.json",
            excluded_entity_ids={OBSERVER_ID},
            app_utils=object(),
            simulation_app=object(),
        )


def test_evaluator_world_rejects_unbounded_physical_geometry(monkeypatch, tmp_path) -> None:
    payload = _manifest()
    payload["entities"][0]["dimensions_m"] = [1_000_001, 0.3, 0.2]
    _configure(monkeypatch, tmp_path, payload)

    with pytest.raises(ValueError, match="outside local metric bounds"):
        evaluator_world.instantiate_physical_world(
            object(),
            _scene(),
            request_path=tmp_path / "request.json",
            excluded_entity_ids={OBSERVER_ID},
            app_utils=object(),
            simulation_app=object(),
        )
