import { describe, expect, it } from "vitest";

import type { SpatialComparison } from "./spatialComparison";
import { createSpatialComparisonLayers } from "./spatialComparisonLayers";
import type { SpatialEntityPlacement } from "./spatialPlacements";

function placement(entityId: string): SpatialEntityPlacement {
  return {
    id: `transform-${entityId}`,
    entity_id: entityId,
    canonical_name: entityId,
    entity_type: "object",
    position: [0, 0, 0],
    orientation_degrees: [0, 0, 0],
    geometry: { kind: "box", dimensions_m: [1, 1, 1] },
    render_mode: "overlay_and_reconstruction",
    frame_path_entity_ids: [entityId],
    observed_at: null,
    confidence: 1,
    color: null,
    icon: null,
  };
}

describe("createSpatialComparisonLayers", () => {
  it("renders only changed baseline entities and their movement vectors", () => {
    const moved = placement("moved");
    const unchanged = placement("unchanged");
    const disappeared = placement("disappeared");
    const comparison: SpatialComparison = {
      baseline: [moved, unchanged, disappeared],
      movements: [
        {
          entityId: moved.entity_id,
          name: moved.canonical_name,
          from: [0, 0, 0],
          to: [1, 0, 0],
          distanceM: 1,
        },
      ],
      appeared: [],
      disappeared: [disappeared],
      maximumDistanceM: 1,
    };

    const layers = createSpatialComparisonLayers(comparison, new Map());
    expect(layers.map((layer) => layer.id)).toEqual([
      "spatial-comparison-baseline-geometry",
      "spatial-comparison-movements",
    ]);
    expect(
      (layers[0].props.data as SpatialEntityPlacement[]).map(
        (item) => item.entity_id,
      ),
    ).toEqual(["moved", "disappeared"]);
    expect(layers[1].props.data).toHaveLength(1);
  });
});
