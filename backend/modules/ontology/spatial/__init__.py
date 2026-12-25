"""Local-coordinate geometry and frame projections for ontology entities."""

from backend.modules.ontology.spatial.geometry import (
    bind_glb_geometry,
    ensure_box_geometry,
)
from backend.modules.ontology.spatial.placements import (
    SpatialObservation,
    place_entity,
    project_spatial_observations,
    set_frame_transform,
)
from backend.modules.ontology.spatial.snapshots import (
    capture_spatial_world_snapshot,
    verify_spatial_world_snapshot,
)

__all__ = [
    "SpatialObservation",
    "bind_glb_geometry",
    "capture_spatial_world_snapshot",
    "ensure_box_geometry",
    "place_entity",
    "project_spatial_observations",
    "set_frame_transform",
    "verify_spatial_world_snapshot",
]
