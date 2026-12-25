import { describe, expect, it } from "vitest";

import type { GeoTracksResult } from "./geoTracksApi";
import type { GeoTrackScene } from "./geoTracks";
import {
  interleaveGeoTrackEntityChunks,
  mergeGeoTrackResults,
} from "./geoTrackRequests";
import { geoTracksForScope } from "./useGeoTracks";
import { mergeProjectedScene } from "./mergeProjectedScene";

const RESULT: GeoTracksResult = {
  entity_ids: ["truck-1"],
  tracks: [],
  start: "2026-08-11T20:00:00Z",
  end: "2026-08-11T21:00:00Z",
  granularity: "raw",
  entity_cap: 200,
  point_budget: 100_000,
  provenances: [],
};

describe("geoTracksForScope", () => {
  it("retains the complete scene while a new live window loads", () => {
    const settled = { scope: "project-a|truck-1", value: RESULT };
    expect(geoTracksForScope(settled, "project-a|truck-1")).toBe(RESULT);
  });

  it("never leaks retained tracks into another project or entity set", () => {
    const settled = { scope: "project-a|truck-1", value: RESULT };
    expect(geoTracksForScope(settled, "project-b|truck-1")).toBeNull();
    expect(geoTracksForScope(settled, "project-a|truck-2")).toBeNull();
  });
});

describe("mergeGeoTrackResults", () => {
  it("makes an independently completed moving type visible immediately", () => {
    const live = {
      ...RESULT,
      entity_ids: ["bus-1"],
      tracks: [
        {
          entity_id: "bus-1",
          entity_type: "live_vehicle",
          status: "ok" as const,
          granularity: "raw" as const,
          start: RESULT.start,
          end: RESULT.end,
          point_count: 1,
          point_budget: 100_000,
          suggested_granularity: null,
          segments: [],
        },
      ],
    };
    const merged = mergeGeoTrackResults(RESULT, live);
    expect(merged.entity_ids).toEqual(["truck-1", "bus-1"]);
    expect(merged.tracks.map((track) => track.entity_id)).toEqual(["bus-1"]);
  });
});

describe("interleaveGeoTrackEntityChunks", () => {
  it("bounds requests and gives each moving type an early read", () => {
    expect(
      interleaveGeoTrackEntityChunks(
        [
          ["truck-1", "truck-2", "truck-3", "truck-4", "truck-5"],
          ["bus-1", "bus-2", "bus-3", "bus-4", "bus-5", "bus-6"],
        ],
        4,
      ),
    ).toEqual([
      ["truck-1", "truck-2", "truck-3", "truck-4"],
      ["bus-1", "bus-2", "bus-3", "bus-4"],
      ["truck-5"],
      ["bus-5", "bus-6"],
    ]);
  });

  it("rejects an invalid request size", () => {
    expect(() => interleaveGeoTrackEntityChunks([["bus-1"]], 0)).toThrow(
      "positive integer",
    );
  });
});

describe("mergeProjectedScene", () => {
  const baseline: GeoTrackScene = {
    windowStartEpochSeconds: 100,
    windowEndEpochSeconds: 200,
    trails: [
      {
        entityId: "truck-18",
        entityName: "Truck 18",
        entityType: "live_vehicle",
        sourceKey: "observed:truck-18",
        provenance: "observed",
        path: [[-88, 43]],
        timestamps: [0],
        epochSeconds: [100],
      },
      {
        entityId: "truck-27",
        entityName: "Truck 27",
        entityType: "live_vehicle",
        sourceKey: "planned:truck-27",
        provenance: "planned",
        path: [[-88.1, 43.1]],
        timestamps: [0],
        epochSeconds: [100],
      },
    ],
    suppliedPaths: [],
    fixes: [],
    incomplete: [],
    outOfRangePoints: 0,
  };
  const projection: GeoTrackScene = {
    ...baseline,
    trails: [
      {
        entityId: "truck-18",
        entityName: "Truck 18",
        entityType: "live_vehicle",
        sourceKey: "planned:simulation:operation-1",
        provenance: "planned",
        path: [[-87.9, 42.9]],
        timestamps: [0],
        epochSeconds: [100],
      },
    ],
  };

  it("replaces projected resources while retaining unrelated scheduled activity", () => {
    const merged = mergeProjectedScene(baseline, projection);

    expect(merged?.trails.map((trail) => trail.entityId)).toEqual([
      "truck-27",
      "truck-18",
    ]);
    expect(merged?.trails[1]?.sourceKey).toBe(
      "planned:simulation:operation-1",
    );
  });
});

