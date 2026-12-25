import pytest

from backend.modules.ontology.spatial.placement_assurance import spatial_placement_assurance


def test_proposed_parametric_placement_stays_visibly_provisional() -> None:
    assert spatial_placement_assurance(
        geometry_kind="box",
        geometry_review_status="accepted",
        transform_review_status="proposed",
        transform_source_locator=None,
    ) == {
        "status": "proposed",
        "geometry_fidelity": "parametric_envelope",
        "geometry_review_status": "accepted",
        "placement_review_status": "proposed",
        "placement_evidence": "projection_only",
    }


def test_source_geometry_with_a_located_accepted_transform_is_accepted() -> None:
    assert (
        spatial_placement_assurance(
            geometry_kind="glb",
            geometry_review_status="accepted",
            transform_review_status="accepted",
            transform_source_locator={"kind": "file", "line": 8},
        )["status"]
        == "accepted"
    )


def test_accepted_transform_without_a_direct_locator_is_not_overstated() -> None:
    assurance = spatial_placement_assurance(
        geometry_kind="glb",
        geometry_review_status="accepted",
        transform_review_status="accepted",
        transform_source_locator=None,
    )

    assert assurance["status"] == "accepted_unlocated"
    assert assurance["placement_evidence"] == "projection_only"


def test_empty_locator_is_not_treated_as_source_evidence() -> None:
    assurance = spatial_placement_assurance(
        geometry_kind="glb",
        geometry_review_status="accepted",
        transform_review_status="accepted",
        transform_source_locator={},
    )

    assert assurance["status"] == "accepted_unlocated"
    assert assurance["placement_evidence"] == "projection_only"


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("geometry_review_status", "unknown", "geometry review status"),
        ("transform_review_status", "unknown", "transform review status"),
        ("transform_source_locator", "not-a-locator", "source locator"),
    ],
)
def test_invalid_assurance_inputs_fail_closed(
    field: str,
    value: object,
    message: str,
) -> None:
    arguments = {
        "geometry_kind": "glb",
        "geometry_review_status": "accepted",
        "transform_review_status": "accepted",
        "transform_source_locator": None,
    }
    arguments[field] = value

    with pytest.raises(ValueError, match=message):
        spatial_placement_assurance(**arguments)  # type: ignore[arg-type]
