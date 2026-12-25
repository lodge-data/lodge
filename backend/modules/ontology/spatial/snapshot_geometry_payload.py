"""Immutable geometry payloads for ontology spatial-world snapshots."""

from __future__ import annotations

from typing import Any

from backend.models.knowledge.site_models import SiteModelEntityGeometry


def geometry_payload(
    geometry: SiteModelEntityGeometry | None, *, is_root: bool
) -> dict[str, Any] | None:
    if is_root:
        payload: dict[str, Any] = {"kind": "site_model"}
        if geometry is not None:
            payload["binding_id"] = str(geometry.id)
            payload["visual_node_bindings"] = geometry.visual_node_bindings
        return payload
    if geometry is None:
        return None
    payload = {
        "binding_id": str(geometry.id),
        "kind": geometry.geometry_kind,
        "projection_run_id": str(geometry.projection_run_id),
        "projector_id": geometry.projector_id,
        "write_scope": geometry.write_scope,
        "confidence": geometry.confidence,
        "review_status": geometry.review_status,
        "render_mode": geometry.render_mode,
    }
    if geometry.geometry_kind == "box":
        payload["dimensions_m"] = [geometry.width_m, geometry.depth_m, geometry.height_m]
        return payload
    if not _is_sha256(geometry.source_content_hash):
        raise ValueError("GLB entity geometry source is missing its SHA-256")
    payload.update(
        {
            "source_file_id": str(geometry.source_file_id),
            "source_content_hash": geometry.source_content_hash,
            "storage_path": geometry.storage_path,
            "visual_node_paths": geometry.visual_node_paths,
            "visual_node_bindings": geometry.visual_node_bindings,
            "visual_node_frames": geometry.visual_node_frames,
        }
    )
    if geometry.bounds_width_m is not None:
        payload["local_bounds_m"] = {
            "center": [
                geometry.bounds_center_x_m,
                geometry.bounds_center_y_m,
                geometry.bounds_center_z_m,
            ],
            "dimensions": [
                geometry.bounds_width_m,
                geometry.bounds_depth_m,
                geometry.bounds_height_m,
            ],
            "basis": "source_visual_aabb",
        }
    elif geometry.bounds_error:
        payload["local_bounds_error"] = geometry.bounds_error
    return payload


def _is_sha256(value: str | None) -> bool:
    return bool(
        value and len(value) == 64 and all(character in "0123456789abcdef" for character in value)
    )


__all__ = ["geometry_payload"]
