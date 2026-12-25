from __future__ import annotations

from dataclasses import replace

from integrations.isaac_sim.franka_drawer_comparison import (
    COMPARISON_CONTROL_SCHEMA,
    build_franka_drawer_comparison_manifest,
    comparison_control_from_manifest,
)
from integrations.isaac_sim.franka_drawer_contract import (
    LEARNED_TASK_TYPE,
    parse_franka_drawer_spec,
)


def _spec():
    return parse_franka_drawer_spec(
        {
            "task_type": LEARNED_TASK_TYPE,
            "parameters": {
                "manipulator_role": "manipulator",
                "cabinet_role": "cabinet",
                "drawer_role": "drawer",
                "target_role": "target",
            },
        }
    )


def _manifest(spec=None, **overrides):
    values = {
        "spec": spec or _spec(),
        "world_snapshot": {"id": "snapshot", "sha256": "a" * 64},
        "root_frame_entity_id": "root",
        "role_entity_ids": {
            "manipulator": "robot",
            "cabinet": "cabinet",
            "drawer": "drawer",
            "target": "target",
        },
        "entity_transforms": {"robot": {"position_m": [0.0, 0.0, 0.0]}},
        "requested_opening_m": 0.3,
        "initial_opening_m": 0.0,
        "initial_joint_positions": [0.0, 0.1],
        "joint_names": ["left", "right"],
        "lower_limits": [-1.0, -1.0],
        "upper_limits": [1.0, 1.0],
        "maximum_velocities": [2.0, 2.0],
        "cabinet_asset_sha256": "b" * 64,
        "site_model_source_sha256": "c" * 64,
        "instantiated_entity_ids": ["fixture"],
        "skipped_entity_ids": ["robot", "cabinet"],
        "static_collider_count": 1,
        "isaac_version": ["6", "0", "1"],
        "physics_dt_seconds": 0.0025,
        "decimation": 1,
    }
    values.update(overrides)
    return build_franka_drawer_comparison_manifest(**values)


def _control(spec=None, **overrides):
    return comparison_control_from_manifest(_manifest(spec, **overrides))


def test_motion_source_is_the_only_deliberately_variable_dimension() -> None:
    learned = _spec()
    recorded = replace(learned, motion_source="recorded")

    assert _control(learned) == _control(recorded)
    assert _control(learned)["schema"] == COMPARISON_CONTROL_SCHEMA
    assert all(len(value) == 64 for key, value in _control(learned).items() if key != "schema")


def test_changed_physics_or_acceptance_is_not_attested_as_identical() -> None:
    baseline = _control()

    changed_physics = _control(physics_dt_seconds=0.005)
    changed_acceptance = _control(spec=replace(_spec(), goal_tolerance_m=0.1))

    assert baseline["physics_contract_sha256"] != changed_physics["physics_contract_sha256"]
    assert baseline["timing_contract_sha256"] != changed_physics["timing_contract_sha256"]
    assert baseline["acceptance_contract_sha256"] != changed_acceptance[
        "acceptance_contract_sha256"
    ]


def test_control_cannot_be_recomputed_from_an_incomplete_manifest() -> None:
    manifest = _manifest()
    del manifest["collision_contract"]

    import pytest

    with pytest.raises(ValueError, match="malformed"):
        comparison_control_from_manifest(manifest)
