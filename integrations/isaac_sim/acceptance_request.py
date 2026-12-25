"""Governed request fixture for the standalone Isaac runtime acceptance."""

from __future__ import annotations

from typing import Any

try:
    from .acceptance_world_inputs import ENVIRONMENT_ID, MESH_ENVIRONMENT_ID
except ImportError:
    from acceptance_world_inputs import (  # type: ignore[no-redef]
        ENVIRONMENT_ID,
        MESH_ENVIRONMENT_ID,
    )

PROTOCOL_VERSION = "lodge.external-task.v1"
RESOURCE_ID = "20000000-0000-4000-8000-000000000001"
ITEM_ID = "20000000-0000-4000-8000-000000000002"
DESTINATION_ID = "20000000-0000-4000-8000-000000000003"
ROOT_ID = "20000000-0000-4000-8000-000000000004"
OBSERVER_ID = "20000000-0000-4000-8000-000000000007"
SECONDARY_OBSERVER_ID = "20000000-0000-4000-8000-000000000008"
EXPECTED_ITEM_POSITION_M = (-0.3, 0.2, 0.08575)


def acceptance_request(
    *,
    active_perception: bool = True,
    evidence_informed_replan: bool = False,
) -> dict[str, Any]:
    request = {
        "protocol_version": PROTOCOL_VERSION,
        "operation_run_id": "10000000-0000-4000-8000-000000000001",
        "task_type": "isaac.franka.pick_place.v1",
        "world_snapshot": {
            "id": "10000000-0000-4000-8000-000000000002",
            "content_hash": "a" * 64,
            "captured_at": "2026-08-20T00:00:00+00:00",
            "site_model_id": "10000000-0000-4000-8000-000000000003",
        },
        "roles": {
            "manipulator": [
                _entity(
                    RESOURCE_ID,
                    "Isaac Franka arm",
                    [0.0, 0.0, 0.0],
                    [0.6, 0.6, 0.9],
                )
            ],
            "payload": [
                _entity(
                    ITEM_ID,
                    "Isaac pick cube",
                    [0.4, 0.2, 0.0258],
                    [0.0515, 0.0515, 0.0515],
                )
            ],
            "destination": [
                _entity(
                    DESTINATION_ID,
                    "Isaac target tray",
                    [-0.3, 0.2, 0.04],
                    [0.3, 0.3, 0.04],
                )
            ],
            "observer_primary": [
                _entity(
                    OBSERVER_ID,
                    "Isaac primary line-of-sight sensor",
                    [-0.4, -0.4, 0.8],
                    [0.08, 0.08, 0.08],
                )
            ],
            "observer_secondary": [
                _entity(
                    SECONDARY_OBSERVER_ID,
                    "Isaac secondary line-of-sight sensor",
                    [0.35, -0.35, 0.75],
                    [0.08, 0.08, 0.08],
                )
            ],
        },
        "root_frame": {"entity_id": ROOT_ID, "name": "Franka workcell"},
        "parameters": {
            "place_offset_m": [0.0, 0.0, 0.08],
            "line_of_sight_sensor": [
                _sensor(
                    "observer_primary",
                    sample_interval_frames=30,
                    confidence=0.92,
                    standoff_m=0.75,
                    height_offset_m=0.15,
                    seed=1701,
                    dropout_probability=0.2,
                    position_noise_max_m=0.015,
                    identity_candidates=(ENVIRONMENT_ID, MESH_ENVIRONMENT_ID),
                ),
                _sensor(
                    "observer_secondary",
                    sample_interval_frames=20,
                    confidence=0.87,
                    standoff_m=0.55,
                    height_offset_m=0.3,
                    seed=2903,
                    dropout_probability=0.35,
                    position_noise_max_m=0.03,
                ),
            ],
        },
    }
    if evidence_informed_replan:
        request["parameters"]["pre_action_perception"] = {
            "target_role": "payload",
            "frames": 60,
        }
        for sensor in request["parameters"]["line_of_sight_sensor"]:
            sensor.pop("identity_model", None)
            sensor["active_viewpoint"]["target_entity_ids"] = [ITEM_ID]
    if not active_perception:
        for sensor in request["parameters"]["line_of_sight_sensor"]:
            sensor.pop("active_viewpoint")
    return request


def acceptance_measurement_models(
    request: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    request = request or acceptance_request()
    roles = request["roles"]
    return {
        roles[sensor["observer_role"]][0]["entity_id"]: {
            "kind": "deterministic_bounded_uniform_v1",
            **sensor["measurement_model"],
        }
        for sensor in request["parameters"]["line_of_sight_sensor"]
    }


def acceptance_identity_models(
    request: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    request = request or acceptance_request()
    roles = request["roles"]
    return {
        roles[sensor["observer_role"]][0]["entity_id"]: (
            {
                "kind": "configured_candidate_sets_v1",
                **sensor["identity_model"],
            }
            if "identity_model" in sensor
            else {"kind": "none", "candidate_sets": []}
        )
        for sensor in request["parameters"]["line_of_sight_sensor"]
    }


def _entity(
    entity_id: str,
    name: str,
    position_m: list[float],
    dimensions_m: list[float],
) -> dict[str, Any]:
    return {
        "entity_id": entity_id,
        "name": name,
        "position_m": position_m,
        "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
        "geometry": {"kind": "box", "dimensions_m": dimensions_m},
    }


def _sensor(
    observer_role: str,
    *,
    sample_interval_frames: int,
    confidence: float,
    standoff_m: float,
    height_offset_m: float,
    seed: int,
    dropout_probability: float,
    position_noise_max_m: float,
    identity_candidates: tuple[str, str] | None = None,
) -> dict[str, Any]:
    sensor = {
        "observer_role": observer_role,
        "local_forward": [0.0, 1.0, 0.0],
        "field_of_view_degrees": 30.0,
        "max_range_m": 2.0,
        "sample_interval_frames": sample_interval_frames,
        "confidence": confidence,
        "measurement_model": {
            "seed": seed,
            "dropout_probability": dropout_probability,
            "position_noise_max_m": position_noise_max_m,
        },
        "active_viewpoint": {
            "target_entity_ids": [ENVIRONMENT_ID],
            "candidate_count": 8,
            "standoff_m": standoff_m,
            "height_offset_m": height_offset_m,
            "clearance_m": 0.05,
            "motion_frames": 30,
        },
    }
    if identity_candidates is not None:
        sensor["identity_model"] = {
            "candidate_sets": [
                {
                    "detection_id": "primary-environment-track",
                    "candidates": [
                        {"entity_id": identity_candidates[0], "likelihood": 0.55},
                        {"entity_id": identity_candidates[1], "likelihood": 0.45},
                    ],
                }
            ]
        }
    return sensor


__all__ = [
    "DESTINATION_ID",
    "EXPECTED_ITEM_POSITION_M",
    "ITEM_ID",
    "OBSERVER_ID",
    "PROTOCOL_VERSION",
    "RESOURCE_ID",
    "ROOT_ID",
    "SECONDARY_OBSERVER_ID",
    "acceptance_identity_models",
    "acceptance_measurement_models",
    "acceptance_request",
]
