"""Plain-language assurance state for rendered spatial placements."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_ACCEPTED,
    REVIEW_STATUS_MANUAL_ASSERTED,
    REVIEW_STATUS_PROPOSED,
    REVIEW_STATUSES,
)


def spatial_placement_assurance(
    *,
    geometry_kind: str,
    geometry_review_status: str,
    transform_review_status: str,
    transform_source_locator: dict[str, Any] | None,
) -> dict[str, Any]:
    """Describe fidelity and provenance without promoting a render to qualification evidence."""

    if geometry_kind not in {"box", "glb"}:
        raise ValueError("spatial placement geometry kind is invalid")
    if geometry_review_status not in REVIEW_STATUSES:
        raise ValueError("spatial placement geometry review status is invalid")
    if transform_review_status not in REVIEW_STATUSES:
        raise ValueError("spatial placement transform review status is invalid")
    if transform_source_locator is not None and not isinstance(transform_source_locator, dict):
        raise ValueError("spatial placement transform source locator is invalid")
    geometry_fidelity = "source_geometry" if geometry_kind == "glb" else "parametric_envelope"
    placement_evidence = "source_located" if transform_source_locator else "projection_only"
    statuses = {geometry_review_status, transform_review_status}
    if REVIEW_STATUS_PROPOSED in statuses:
        status = "proposed"
    elif REVIEW_STATUS_MANUAL_ASSERTED in statuses:
        status = "manual_assertion"
    elif not transform_source_locator:
        status = "accepted_unlocated"
    elif statuses == {REVIEW_STATUS_ACCEPTED}:
        status = "accepted"
    else:
        status = "review_required"
    return {
        "status": status,
        "geometry_fidelity": geometry_fidelity,
        "geometry_review_status": geometry_review_status,
        "placement_review_status": transform_review_status,
        "placement_evidence": placement_evidence,
    }


__all__ = ["spatial_placement_assurance"]
