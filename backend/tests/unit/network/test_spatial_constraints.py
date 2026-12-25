from __future__ import annotations

import math
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from backend.modules.ontology.spatial.constraints import evaluate_spatial_constraints
from backend.modules.ontology.spatial.frame_graph import SpatialPose


def test_rotated_support_is_evaluated_in_the_reference_frame() -> None:
    subject_id, reference_id = uuid.uuid4(), uuid.uuid4()
    quarter_turn_y = (0.0, math.sqrt(0.5), 0.0, math.sqrt(0.5))
    relationship = _relationship(subject_id, reference_id, "support")
    audits = evaluate_spatial_constraints(
        relationships=[relationship],
        geometries=[
            _geometry(subject_id, (0.1, 0.1, 0.1)),
            _geometry(reference_id, (1.0, 1.0, 1.0)),
        ],
        resolved_poses={
            reference_id: _resolved((0.0, 0.0, 0.0), quarter_turn_y),
            subject_id: _resolved((0.55, 0.0, 0.0), quarter_turn_y),
        },
    )

    audit = audits[subject_id][0]
    assert audit["status"] == "satisfied"
    assert abs(audit["metrics"]["support_plane_gap_m"]) < 1e-9


def test_rotated_boxes_use_full_obb_separation_axes() -> None:
    subject_id, reference_id = uuid.uuid4(), uuid.uuid4()
    eighth_turn_z = (0.0, 0.0, math.sin(math.pi / 8), math.cos(math.pi / 8))
    relationship = _relationship(subject_id, reference_id, "separation")
    shared = {
        subject_id: _resolved((0.0, 0.0, 0.0), eighth_turn_z),
        reference_id: _resolved((0.1, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
    }
    audits = evaluate_spatial_constraints(
        relationships=[relationship],
        geometries=[
            _geometry(subject_id, (0.4, 0.2, 0.2)),
            _geometry(reference_id, (0.4, 0.2, 0.2)),
        ],
        resolved_poses=shared,
    )

    assert audits[subject_id][0]["status"] == "violated"
    assert audits[subject_id][0]["metrics"]["maximum_separating_gap_m"] < 0


def test_glb_local_bounds_offset_is_evaluated_as_source_geometry() -> None:
    subject_id, reference_id = uuid.uuid4(), uuid.uuid4()
    relationship = _relationship(subject_id, reference_id, "support")
    glb = SimpleNamespace(
        entity_id=subject_id,
        geometry_kind="glb",
        width_m=None,
        depth_m=None,
        height_m=None,
        bounds_center_x_m=0.0,
        bounds_center_y_m=0.0,
        bounds_center_z_m=0.1,
        bounds_width_m=0.2,
        bounds_depth_m=0.2,
        bounds_height_m=0.2,
    )
    audits = evaluate_spatial_constraints(
        relationships=[relationship],
        geometries=[glb, _geometry(reference_id, (1.0, 1.0, 0.2))],
        resolved_poses={
            reference_id: _resolved((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
            subject_id: _resolved((0.0, 0.0, 0.1), (0.0, 0.0, 0.0, 1.0)),
        },
    )

    audit = audits[subject_id][0]
    assert audit["status"] == "satisfied"
    assert audit["subject_geometry_basis"] == "source_visual_aabb"
    assert audit["reference_geometry_basis"] == "declared_box"
    assert audit["metrics"]["support_plane_gap_m"] == 0.0


def test_glb_without_measurable_bounds_keeps_the_extraction_reason() -> None:
    subject_id, reference_id = uuid.uuid4(), uuid.uuid4()
    relationship = _relationship(subject_id, reference_id, "support")
    unmeasured = SimpleNamespace(
        entity_id=subject_id,
        geometry_kind="glb",
        bounds_center_x_m=None,
        bounds_center_y_m=None,
        bounds_center_z_m=None,
        bounds_width_m=None,
        bounds_depth_m=None,
        bounds_height_m=None,
        bounds_error="compressed position accessor cannot be measured",
    )

    audits = evaluate_spatial_constraints(
        relationships=[relationship],
        geometries=[unmeasured, _geometry(reference_id, (1.0, 1.0, 0.2))],
        resolved_poses={
            reference_id: _resolved((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
            subject_id: _resolved((0.0, 0.0, 0.2), (0.0, 0.0, 0.0, 1.0)),
        },
    )

    assert audits[subject_id][0]["status"] == "unevaluated"
    assert audits[subject_id][0]["reason"] == "compressed position accessor cannot be measured"


def test_side_face_contact_reports_gap_alignment_and_overlap() -> None:
    subject_id, reference_id = uuid.uuid4(), uuid.uuid4()
    relationship = _relationship(
        subject_id,
        reference_id,
        "contact",
        subject_face="x-",
        reference_face="x+",
        minimum_overlap_m=0.05,
    )
    audits = evaluate_spatial_constraints(
        relationships=[relationship],
        geometries=[
            _geometry(subject_id, (0.2, 0.2, 0.2)),
            _geometry(reference_id, (1.0, 1.0, 1.0)),
        ],
        resolved_poses={
            reference_id: _resolved((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
            subject_id: _resolved((0.6, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
        },
    )

    audit = audits[subject_id][0]
    assert audit["status"] == "satisfied"
    assert audit["metrics"] == {
        "face_plane_gap_m": 0.0,
        "normal_alignment_error_deg": 0.0,
        "minimum_tangential_overlap_m": 0.2,
        "required_overlap_m": 0.05,
    }


def test_side_face_contact_rejects_the_wrong_subject_face() -> None:
    subject_id, reference_id = uuid.uuid4(), uuid.uuid4()
    relationship = _relationship(
        subject_id,
        reference_id,
        "contact",
        subject_face="x+",
        reference_face="x+",
    )
    audits = evaluate_spatial_constraints(
        relationships=[relationship],
        geometries=[
            _geometry(subject_id, (0.2, 0.2, 0.2)),
            _geometry(reference_id, (1.0, 1.0, 1.0)),
        ],
        resolved_poses={
            reference_id: _resolved((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
            subject_id: _resolved((0.6, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
        },
    )

    audit = audits[subject_id][0]
    assert audit["status"] == "violated"
    assert audit["metrics"]["face_plane_gap_m"] == pytest.approx(0.2)
    assert audit["metrics"]["normal_alignment_error_deg"] == pytest.approx(180.0)


def test_side_face_contact_is_evaluated_in_the_rotated_reference_frame() -> None:
    subject_id, reference_id = uuid.uuid4(), uuid.uuid4()
    quarter_turn_z = (0.0, 0.0, math.sqrt(0.5), math.sqrt(0.5))
    relationship = _relationship(
        subject_id,
        reference_id,
        "contact",
        subject_face="x-",
        reference_face="x+",
    )
    audits = evaluate_spatial_constraints(
        relationships=[relationship],
        geometries=[
            _geometry(subject_id, (0.2, 0.2, 0.2)),
            _geometry(reference_id, (1.0, 1.0, 1.0)),
        ],
        resolved_poses={
            reference_id: _resolved((0.0, 0.0, 0.0), quarter_turn_z),
            subject_id: _resolved((0.0, 0.6, 0.0), quarter_turn_z),
        },
    )

    audit = audits[subject_id][0]
    assert audit["status"] == "satisfied"
    assert audit["metrics"]["face_plane_gap_m"] == pytest.approx(0.0)
    assert audit["metrics"]["normal_alignment_error_deg"] == pytest.approx(0.0)


def test_face_contact_rejects_coplanar_faces_without_tangential_overlap() -> None:
    subject_id, reference_id = uuid.uuid4(), uuid.uuid4()
    relationship = _relationship(
        subject_id,
        reference_id,
        "contact",
        subject_face="x-",
        reference_face="x+",
    )
    audits = evaluate_spatial_constraints(
        relationships=[relationship],
        geometries=[
            _geometry(subject_id, (0.2, 0.2, 0.2)),
            _geometry(reference_id, (1.0, 1.0, 1.0)),
        ],
        resolved_poses={
            reference_id: _resolved((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
            subject_id: _resolved((0.6, 0.0, 0.8), (0.0, 0.0, 0.0, 1.0)),
        },
    )

    audit = audits[subject_id][0]
    assert audit["status"] == "violated"
    assert audit["metrics"]["face_plane_gap_m"] == pytest.approx(0.0)
    assert audit["metrics"]["minimum_tangential_overlap_m"] == pytest.approx(-0.2)


def test_contact_requires_explicit_valid_faces() -> None:
    subject_id, reference_id = uuid.uuid4(), uuid.uuid4()
    relationship = _relationship(subject_id, reference_id, "contact")

    with pytest.raises(ValueError, match="contact requires valid subject_face"):
        evaluate_spatial_constraints(
            relationships=[relationship],
            geometries=[
                _geometry(subject_id, (0.2, 0.2, 0.2)),
                _geometry(reference_id, (1.0, 1.0, 1.0)),
            ],
            resolved_poses={
                reference_id: _resolved((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
                subject_id: _resolved((0.6, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
            },
        )


@pytest.mark.parametrize(
    ("kind", "extra", "message"),
    [
        ("support", {"subject_face": "z-", "reference_face": "z+"}, "face fields require contact"),
        ("containment", {"angular_tolerance_deg": 1.0}, "contact fields require contact"),
        ("separation", {"minimum_overlap_m": 0.1}, "contact fields require contact"),
        (
            "contact",
            {
                "subject_face": "x-",
                "reference_face": "x+",
                "angular_tolerance_deg": math.inf,
            },
            "outside supported bounds",
        ),
        (
            "contact",
            {
                "subject_face": "x-",
                "reference_face": "x+",
                "minimum_overlap_m": -0.1,
            },
            "outside supported bounds",
        ),
    ],
)
def test_contact_policy_fields_fail_closed(
    kind: str,
    extra: dict[str, Any],
    message: str,
) -> None:
    subject_id, reference_id = uuid.uuid4(), uuid.uuid4()
    relationship = _relationship(subject_id, reference_id, kind, **extra)

    with pytest.raises(ValueError, match=message):
        evaluate_spatial_constraints(
            relationships=[relationship],
            geometries=[
                _geometry(subject_id, (0.2, 0.2, 0.2)),
                _geometry(reference_id, (1.0, 1.0, 1.0)),
            ],
            resolved_poses={
                reference_id: _resolved((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
                subject_id: _resolved((0.6, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)),
            },
        )


def _relationship(
    subject_id: uuid.UUID,
    reference_id: uuid.UUID,
    kind: str,
    **constraint: Any,
) -> Any:
    return SimpleNamespace(
        id=uuid.uuid4(),
        from_entity_id=subject_id,
        to_entity_id=reference_id,
        relationship_type=f"project_defined_{uuid.uuid4().hex[:8]}",
        properties={
            "spatial_constraint": {
                "schema": "lodge.spatial-constraint.v1",
                "kind": kind,
                **constraint,
            }
        },
    )


def _geometry(entity_id: uuid.UUID, dimensions: tuple[float, float, float]) -> Any:
    return SimpleNamespace(
        entity_id=entity_id,
        geometry_kind="box",
        width_m=dimensions[0],
        depth_m=dimensions[1],
        height_m=dimensions[2],
        bounds_center_x_m=None,
        bounds_center_y_m=None,
        bounds_center_z_m=None,
        bounds_width_m=None,
        bounds_depth_m=None,
        bounds_height_m=None,
    )


def _resolved(
    position: tuple[float, float, float],
    quaternion: tuple[float, float, float, float],
) -> Any:
    return SimpleNamespace(pose=SpatialPose(position=position, quaternion=quaternion))
