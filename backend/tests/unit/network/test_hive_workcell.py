from __future__ import annotations

import pytest

from backend.core.hive_workcell import (
    BOX_PARTS,
    DEFAULT_BOX_FLEET,
    Device,
    box_workcell_plan,
)


def test_default_fleet_composes_complete_box_assembly_capability() -> None:
    plan = box_workcell_plan(DEFAULT_BOX_FLEET)

    assignments = plan.assignments()

    assert len(assignments) == len(BOX_PARTS) * 8
    assert assignments["present-base"] == "carousel-01"
    assert assignments["pick-front"] == "gantry-01"
    assert assignments["orient-right"] == "cradle-01"
    assert assignments["verify-force-lid"] == "load-cell-01"
    assert assignments["verify-vision-lid"] == "overhead-camera-01"


def test_no_individual_device_can_assemble_the_box() -> None:
    for device in DEFAULT_BOX_FLEET:
        with pytest.raises(ValueError, match="no device provides"):
            box_workcell_plan((device,)).assignments()


def test_missing_capability_names_the_uncovered_operation() -> None:
    fleet_without_force_sensor = tuple(
        device for device in DEFAULT_BOX_FLEET if device.key != "load-cell-01"
    )

    with pytest.raises(
        ValueError,
        match="no device provides 'measure_joint_force'.*'verify-force-base'",
    ):
        box_workcell_plan(fleet_without_force_sensor).assignments()


def test_assignment_is_stable_when_multiple_devices_share_a_capability() -> None:
    extra_camera = Device(
        "overhead-camera-02", frozenset({"estimate_part_pose", "verify_geometry"})
    )

    assignments = box_workcell_plan((*DEFAULT_BOX_FLEET, extra_camera)).assignments()

    assert assignments["inspect-base"] == "overhead-camera-01"

