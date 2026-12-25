from __future__ import annotations

import pytest

from integrations.isaac_sim.articulation_contract import (
    ArticulationCommand,
    JointCandidate,
    layer_asset_dependencies,
    parse_articulation_command,
    select_joint,
    validate_composition_closed_usda,
)


class _LayerDependencies:
    def GetCompositionAssetDependencies(self) -> list[str]:
        return [""]

    def GetExternalAssetDependencies(self) -> list[str]:
        return [" ", "asset.usd"]


def _request(**parameters: object) -> dict[str, object]:
    return {
        "protocol_version": "lodge.external-task.v1",
        "task_type": "isaac.articulation.command.v1",
        "roles": {"articulation": [{"entity_id": "entity-1"}]},
        "parameters": {
            "joint_type": "PhysicsRevoluteJoint",
            "joint_axis": "Z",
            "target_position": -90,
            **parameters,
        },
    }


def _candidate(path: str, *, lower: float = -110, upper: float = 0) -> JointCandidate:
    return JointCandidate(
        prim_path=path,
        type_name="PhysicsRevoluteJoint",
        axis="Z",
        lower_limit=lower,
        upper_limit=upper,
        body1_path=f"{path}/body",
    )


def test_command_uses_role_identity_and_bounded_drive_parameters() -> None:
    command = parse_articulation_command(
        _request(drive_stiffness=2_000, drive_damping=200, drive_max_force=500)
    )

    assert command.entity_id == "entity-1"
    assert command.target_position == -90
    assert command.stiffness == 2_000
    assert command.damping == 200
    assert command.max_force == 500
    assert command.observation_frames == 0
    assert command.emit_continued_stage is False


def test_command_accepts_bounded_observation_and_continuation() -> None:
    command = parse_articulation_command(_request(observation_frames=60, emit_continued_stage=True))

    assert command.observation_frames == 60
    assert command.emit_continued_stage is True


def test_command_accepts_distinct_bounded_additional_joints() -> None:
    command = parse_articulation_command(
        _request(
            additional_joint_commands=[
                {
                    "joint_type": "PhysicsRevoluteJoint",
                    "joint_axis": "Z",
                    "joint_ordinal": 1,
                    "target_position": 90,
                }
            ]
        )
    )

    assert len(command.additional_joints) == 1
    assert command.additional_joints[0].ordinal == 1
    assert command.additional_joints[0].target_position == 90


def test_joint_selection_is_deterministic_and_entity_scoped() -> None:
    command = parse_articulation_command(_request(joint_ordinal=1))

    selected = select_joint([_candidate("/entity/joint_b"), _candidate("/entity/joint_a")], command)

    assert selected.prim_path == "/entity/joint_b"


@pytest.mark.parametrize(
    ("parameters", "message"),
    [
        ({"joint_type": "PhysicsFixedJoint"}, "supported movable joint"),
        ({"joint_axis": "Q"}, "X, Y, or Z"),
        ({"target_position": float("nan")}, "target_position must be between"),
        ({"joint_ordinal": -1}, "joint_ordinal must be an integer"),
        ({"settle_frames": 3_601}, "settle_frames must be an integer"),
        ({"observation_frames": -1}, "observation_frames must be an integer"),
        ({"emit_continued_stage": "yes"}, "emit_continued_stage must be a boolean"),
        ({"additional_joint_commands": [{}]}, "supported movable joint"),
        (
            {
                "additional_joint_commands": [
                    {
                        "joint_type": "PhysicsRevoluteJoint",
                        "joint_axis": "Z",
                        "joint_ordinal": 0,
                        "target_position": -45,
                    }
                ]
            },
            "duplicate joint selectors",
        ),
    ],
)
def test_command_rejects_unbounded_or_unsupported_values(
    parameters: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        parse_articulation_command(_request(**parameters))


def test_joint_selection_enforces_authored_limits() -> None:
    command = parse_articulation_command(_request(target_position=-120))

    with pytest.raises(ValueError, match="authored limits"):
        select_joint([_candidate("/entity/joint")], command)


def test_joint_selection_rejects_ambiguous_missing_ordinal() -> None:
    command = ArticulationCommand(
        **{
            **parse_articulation_command(_request()).__dict__,
            "ordinal": 2,
        }
    )

    with pytest.raises(ValueError, match="did not resolve"):
        select_joint([_candidate("/entity/joint")], command)


def test_physics_stage_preflight_requires_closed_ascii_usd(tmp_path) -> None:
    stage = tmp_path / "scene.usda"
    stage.write_bytes(b'#usda 1.0\n(def Xform "World" {})\n')

    validate_composition_closed_usda(stage)

    stage.write_bytes(b'#usda 1.0\ndef Xform "World" (references = @https://host/asset.usd@) {}\n')
    with pytest.raises(ValueError, match="external asset paths"):
        validate_composition_closed_usda(stage)

    stage.write_bytes(b"PXR-USDC")
    with pytest.raises(ValueError, match="inspectable USDA"):
        validate_composition_closed_usda(stage)


def test_layer_dependencies_ignore_usd_empty_sentinel() -> None:
    assert layer_asset_dependencies(_LayerDependencies()) == {"asset.usd"}
