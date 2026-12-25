import { describe, expect, it } from "vitest";

import type { SpatialEntityPlacement } from "./spatialPlacements";
import { compareSpatialPlacements } from "./spatialComparison";

function placement(
  entityId: string,
  position: [number, number, number],
): SpatialEntityPlacement {
  return {
    id: `transform-${entityId}`,
    entity_id: entityId,
    canonical_name: entityId,
    entity_type: "object",
    position,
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

describe("compareSpatialPlacements", () => {
  it("reports moved, appeared, and disappeared entities without truncation", () => {
    const answer = compareSpatialPlacements(
      [placement("moved", [0, 0, 0]), placement("gone", [2, 0, 0])],
      [placement("moved", [3, 4, 0]), placement("new", [1, 1, 1])],
    );

    expect(answer.movements).toEqual([
      {
        entityId: "moved",
        name: "moved",
        from: [0, 0, 0],
        to: [3, 4, 0],
        distanceM: 5,
      },
    ]);
    expect(answer.appeared.map((item) => item.entity_id)).toEqual(["new"]);
    expect(answer.disappeared.map((item) => item.entity_id)).toEqual(["gone"]);
    expect(answer.maximumDistanceM).toBe(5);
  });

  it("ignores sub-millimetre numerical noise", () => {
    const answer = compareSpatialPlacements(
      [placement("cup", [0, 0, 0])],
      [placement("cup", [0.0005, 0, 0])],
    );

    expect(answer.movements).toEqual([]);
  });
});
