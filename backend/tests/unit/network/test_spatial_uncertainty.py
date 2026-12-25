from __future__ import annotations

import math
import uuid

import pytest

from backend.models.knowledge.site_models import SpatialFrameTransform
from backend.modules.ontology.spatial.frame_graph import resolve_frame_poses
from backend.modules.ontology.spatial.uncertainty import (
    compose_uncertainty,
    normalize_transform_uncertainty,
    serialize_uncertainty,
    transform_uncertainty,
)


def _gaussian(*diagonal: float) -> dict[str, object]:
    covariance = [0.0] * 36
    for index, value in enumerate(diagonal):
        covariance[index * 6 + index] = value
    return {
        "schema": "lodge.spatial-transform-uncertainty.v1",
        "distribution": "gaussian_se3",
        "perturbation": "left_se3",
        "covariance": covariance,
    }


def _bounded(*half_widths: float) -> dict[str, object]:
    return {
        "schema": "lodge.spatial-transform-uncertainty.v1",
        "distribution": "bounded_se3",
        "perturbation": "left_se3",
        "half_widths": list(half_widths),
    }


def _transform(
    *,
    child: uuid.UUID,
    parent: uuid.UUID,
    uncertainty: dict[str, object] | None,
    x_m: float = 0.0,
) -> SpatialFrameTransform:
    return SpatialFrameTransform(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        project_branch_id=None,
        site_model_id=uuid.uuid4(),
        child_entity_id=child,
        parent_entity_id=parent,
        x_m=x_m,
        y_m=0.0,
        z_m=0.0,
        qx=0.0,
        qy=0.0,
        qz=0.0,
        qw=1.0,
        projection_run_id=uuid.uuid4(),
        projector_id="test",
        write_scope="test",
        uncertainty=uncertainty,
    )


def test_uncertainty_validation_rejects_non_psd_covariance() -> None:
    payload = _gaussian(1, 1, 1, 1, 1, 1)
    covariance = payload["covariance"]
    assert isinstance(covariance, list)
    covariance[1] = covariance[6] = 2.0

    with pytest.raises(ValueError, match="positive semidefinite"):
        normalize_transform_uncertainty(payload)


def test_uncertainty_validation_never_tolerates_negative_variance() -> None:
    payload = _gaussian(-1e-8, 1_000_000, 1, 1, 1, 1)

    with pytest.raises(ValueError, match="nonnegative variances"):
        normalize_transform_uncertainty(payload)


def test_uncertainty_validation_rejects_untyped_or_hidden_values() -> None:
    payload = _bounded(0.1, 0.1, 0.1, 0.01, 0.01, 0.01)
    payload["half_widths"] = [True, 0.1, 0.1, 0.01, 0.01, 0.01]
    with pytest.raises(ValueError, match="must contain 6 numbers"):
        normalize_transform_uncertainty(payload)

    payload = _bounded(0.1, 0.1, 0.1, 0.01, 0.01, 0.01)
    payload["undocumented_assumption"] = "independent"
    with pytest.raises(ValueError, match="unsupported fields"):
        normalize_transform_uncertainty(payload)


def test_uncertainty_validation_rejects_invalid_envelope_contract() -> None:
    with pytest.raises(ValueError, match="must be an object"):
        normalize_transform_uncertainty([])  # type: ignore[arg-type]

    payload = _bounded(0.1, 0.1, 0.1, 0.01, 0.01, 0.01)
    payload["schema"] = "lodge.spatial-transform-uncertainty.v2"
    with pytest.raises(ValueError, match="schema must be"):
        normalize_transform_uncertainty(payload)

    payload = _bounded(0.1, 0.1, 0.1, 0.01, 0.01, 0.01)
    payload["perturbation"] = "right_se3"
    with pytest.raises(ValueError, match="must use left_se3"):
        normalize_transform_uncertainty(payload)


def test_gaussian_composition_transports_rotation_into_translation() -> None:
    parent_id, child_id = uuid.uuid4(), uuid.uuid4()
    parent = transform_uncertainty(parent_id, _gaussian(0, 0, 0, 0, 0, 0))
    child = transform_uncertainty(child_id, _gaussian(0, 0, 0, 0, 0, 0.04))
    assert parent is not None and child is not None

    result = compose_uncertainty(
        parent,
        child,
        parent_position=(2.0, 0.0, 0.0),
        parent_quaternion=(0.0, 0.0, 0.0, 1.0),
    )

    assert result is not None
    # A 0.2 rad yaw sigma at a 2 m lever arm induces 0.4 m y sigma.
    assert result.parameters[7] == pytest.approx(0.16)
    summary = serialize_uncertainty(result)
    assert summary["translation_sigma_m"] == pytest.approx([0.0, 0.4, 0.0])
    assert summary["contributing_transform_ids"] == [str(parent_id), str(child_id)]


def test_bounded_path_propagation_is_conservative_and_additive() -> None:
    parent = transform_uncertainty(uuid.uuid4(), _bounded(0.1, 0, 0, 0, 0, 0))
    child = transform_uncertainty(uuid.uuid4(), _bounded(0.2, 0, 0, 0, 0, 0))
    assert parent is not None and child is not None

    result = compose_uncertainty(
        parent,
        child,
        parent_position=(0.0, 0.0, 0.0),
        parent_quaternion=(0.0, 0.0, math.sin(math.pi / 4), math.cos(math.pi / 4)),
    )

    assert result is not None
    assert result.parameters[:3] == pytest.approx((0.1, 0.2, 0.0))
    assert result.method == "first_order_conservative_bounded_se3"


def test_frame_path_fails_closed_when_any_transform_lacks_uncertainty() -> None:
    root, parent, child = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    parent_transform = _transform(
        child=parent,
        parent=root,
        uncertainty=_gaussian(0.01, 0.01, 0.01, 0.001, 0.001, 0.001),
    )
    child_transform = _transform(child=child, parent=parent, uncertainty=None)

    resolved = resolve_frame_poses(
        [parent_transform, child_transform],
        root_entity_id=root,
    )[child]

    assert resolved.uncertainty is None
    assert resolved.missing_uncertainty_transform_ids == (child_transform.id,)
    assert serialize_uncertainty(
        resolved.uncertainty,
        missing_transform_ids=resolved.missing_uncertainty_transform_ids,
    ) == {
        "status": "unknown",
        "reason": "missing_source_uncertainty",
        "missing_transform_ids": [str(child_transform.id)],
    }


def test_mixed_distribution_families_remain_unknown() -> None:
    root, parent, child = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    parent_transform = _transform(
        child=parent,
        parent=root,
        uncertainty=_gaussian(0.01, 0.01, 0.01, 0.001, 0.001, 0.001),
    )
    child_transform = _transform(
        child=child,
        parent=parent,
        uncertainty=_bounded(0.1, 0.1, 0.1, 0.01, 0.01, 0.01),
    )

    resolved = resolve_frame_poses(
        [parent_transform, child_transform],
        root_entity_id=root,
    )[child]

    assert resolved.uncertainty is None
    assert resolved.incompatible_uncertainty_distributions is True
