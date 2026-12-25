import { describe, expect, it } from "vitest";

import {
  parseSpatialCoverageProjection,
  spatialCoverageCounts,
} from "./spatialCoverage";

function response() {
  return {
    algorithm: "lodge.coverage-occupancy.v1",
    site_model_id: "model-1",
    frame_entity_id: "room-1",
    resolution_m: 0.1,
    source_evidence_hash: "a".repeat(64),
    projection_hash: "b".repeat(64),
    ray_count: 2,
    cell_update_count: 3,
    cell_count: 2,
    frontier_count: 1,
    cells: [
      {
        index: [0, 0, 0],
        center_m: [0.05, 0.05, 0.05],
        state: "free",
        occupancy_probability: 0.2,
        confidence: 0.6,
        observation_count: 1,
        free_observation_count: 1,
        occupied_observation_count: 0,
        first_observed_at: "2026-08-25T12:00:00+00:00",
        last_observed_at: "2026-08-25T12:00:00+00:00",
      },
      {
        index: [1, 0, 0],
        center_m: [0.15, 0.05, 0.05],
        state: "occupied",
        occupancy_probability: 0.8,
        confidence: 0.6,
        observation_count: 2,
        free_observation_count: 0,
        occupied_observation_count: 2,
        first_observed_at: "2026-08-25T12:00:00+00:00",
        last_observed_at: "2026-08-25T12:00:01+00:00",
      },
    ],
    frontiers: [
      {
        index: [0, 0, 0],
        center_m: [0.05, 0.05, 0.05],
        confidence: 0.6,
        unknown_face_count: 5,
      },
    ],
    observer_tracks: [
      {
        observer_entity_id: "robot-1",
        source_operation_run_id: "run-1",
        sample_count: 2,
        samples: [
          {
            observed_at: "2026-08-25T12:00:00+00:00",
            position_m: [0.05, 0.05, 0.05],
          },
          {
            observed_at: "2026-08-25T12:00:01+00:00",
            position_m: [0.15, 0.05, 0.05],
          },
        ],
      },
    ],
  };
}

describe("parseSpatialCoverageProjection", () => {
  it("accepts complete evidence-derived coverage and counts states", () => {
    const projection = parseSpatialCoverageProjection(response());

    expect(projection.projection_hash).toBe("b".repeat(64));
    expect(spatialCoverageCounts(projection)).toEqual({
      free: 1,
      occupied: 1,
      uncertain: 0,
    });
  });

  it("rejects count mismatches instead of silently dropping cells", () => {
    expect(() =>
      parseSpatialCoverageProjection({ ...response(), cell_count: 1 }),
    ).toThrow("The exploration map response is invalid.");
  });

  it("rejects unsupported projection algorithms", () => {
    expect(() =>
      parseSpatialCoverageProjection({ ...response(), algorithm: "unknown" }),
    ).toThrow("The exploration map response is invalid.");
  });

  it("rejects duplicate cell identities", () => {
    const invalid = response();
    invalid.cells.push({ ...invalid.cells[0]! });
    invalid.cell_count = invalid.cells.length;

    expect(() => parseSpatialCoverageProjection(invalid)).toThrow(
      "The exploration map response is invalid.",
    );
  });

  it("rejects frontiers that do not reference observed free space", () => {
    const invalid = response();
    invalid.frontiers[0]!.index = [9, 9, 9];
    invalid.frontiers[0]!.center_m = [0.95, 0.95, 0.95];

    expect(() => parseSpatialCoverageProjection(invalid)).toThrow(
      "The exploration map response is invalid.",
    );
  });

  it("rejects duplicate frontier identities", () => {
    const invalid = response();
    invalid.frontiers.push({ ...invalid.frontiers[0]! });
    invalid.frontier_count = invalid.frontiers.length;

    expect(() => parseSpatialCoverageProjection(invalid)).toThrow(
      "The exploration map response is invalid.",
    );
  });

  it("rejects malformed hashes and non-finite geometry", () => {
    expect(() =>
      parseSpatialCoverageProjection({ ...response(), projection_hash: "bad" }),
    ).toThrow("The exploration map response is invalid.");
    const invalid = response();
    invalid.cells[0]!.center_m[0] = Number.NaN;
    expect(() => parseSpatialCoverageProjection(invalid)).toThrow(
      "The exploration map response is invalid.",
    );
  });

  it("rejects geometry that does not match its indexed resolution", () => {
    const invalid = response();
    invalid.cells[0]!.center_m = [4, 5, 6];

    expect(() => parseSpatialCoverageProjection(invalid)).toThrow(
      "The exploration map response is invalid.",
    );
  });

  it("rejects observer tracks with incomplete or unordered samples", () => {
    const incomplete = response();
    incomplete.observer_tracks[0]!.sample_count = 3;
    expect(() => parseSpatialCoverageProjection(incomplete)).toThrow(
      "The exploration map response is invalid.",
    );

    const unordered = response();
    unordered.observer_tracks[0]!.samples.reverse();
    expect(() => parseSpatialCoverageProjection(unordered)).toThrow(
      "The exploration map response is invalid.",
    );
  });

  it("rejects duplicate observer and operation tracks", () => {
    const invalid = response();
    invalid.observer_tracks.push({
      ...invalid.observer_tracks[0]!,
      samples: [...invalid.observer_tracks[0]!.samples],
    });

    expect(() => parseSpatialCoverageProjection(invalid)).toThrow(
      "The exploration map response is invalid.",
    );
  });
});
