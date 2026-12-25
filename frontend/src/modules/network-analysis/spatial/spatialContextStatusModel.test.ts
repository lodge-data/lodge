import { describe, expect, it } from "vitest";

import type { EntityDetail } from "../entity-types";
import type { SpatialCoverageProjection } from "./spatialCoverage";
import type { SpatialEntityPlacement } from "./spatialPlacements";
import { spatialContextStatus } from "./spatialContextStatusModel";

const PLACEMENTS = ["chassis", "mast", "lidar"].map(
  (entity_id, index) =>
    ({ entity_id, position: [index, 0, 0] }) as SpatialEntityPlacement,
);

function coverage(overrides: Partial<SpatialCoverageProjection> = {}) {
  return {
    resolution_m: 0.1,
    cell_count: 0,
    frontier_count: 0,
    ray_count: 0,
    observer_tracks: [],
    ...overrides,
  } as SpatialCoverageProjection;
}

describe("spatialContextStatus", () => {
  it("describes the governed assembly instead of presenting an empty coverage map", () => {
    expect(
      spatialContextStatus({
        placements: PLACEMENTS,
        selectedEntityId: null,
        selectedEntity: null,
        selectionLoading: false,
        coverage: coverage(),
        coverageCounts: { free: 0, occupied: 0, uncertain: 0 },
      }),
    ).toEqual({ kind: "inventory", governedObjectCount: 3 });
  });

  it("reports visible dependencies and the complete governed relationship count", () => {
    const selectedEntity = {
      canonical_name: "Sensor mast",
      relationships_window: { limit: 2, returned: 2, has_more: true, total: 7 },
      relationships: [
        {
          id: "placed",
          relationship_type: "mounted_to",
          direction: "outgoing",
          entity_id: "chassis",
          entity_name: "Chassis",
          entity_type: "engineering_part",
        },
        {
          id: "not-placed",
          relationship_type: "substantiated_by",
          direction: "outgoing",
          entity_id: "manual",
          entity_name: "Manual",
          entity_type: "evidence_source",
        },
      ],
    } as EntityDetail;
    expect(
      spatialContextStatus({
        placements: PLACEMENTS,
        selectedEntityId: "mast",
        selectedEntity,
        selectionLoading: false,
        coverage: null,
        coverageCounts: null,
      }),
    ).toEqual({
      kind: "selection",
      name: "Sensor mast",
      placedDependencyCount: 1,
      governedRelationshipCount: 7,
      loading: false,
      assuranceLabel: "Placement assurance unavailable",
    });
  });

  it("retains occupancy status when the projection contains real observations", () => {
    expect(
      spatialContextStatus({
        placements: PLACEMENTS,
        selectedEntityId: null,
        selectedEntity: null,
        selectionLoading: false,
        coverage: coverage({ cell_count: 5, frontier_count: 2 }),
        coverageCounts: { free: 3, occupied: 1, uncertain: 1 },
      }),
    ).toEqual({
      kind: "coverage",
      free: 3,
      occupied: 1,
      uncertain: 1,
      frontierCount: 2,
      resolutionCentimetres: 10,
    });
  });
});
