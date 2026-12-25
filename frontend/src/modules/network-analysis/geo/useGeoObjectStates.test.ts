import { describe, expect, it } from "vitest";

import {
  deriveGeoObjectStates,
  geoObjectStateChangeInstants,
  type ObjectStateHistoryResponse,
} from "./useGeoObjectStates";

const START = Date.UTC(2026, 7, 11, 10) / 1_000;

const RESPONSE: ObjectStateHistoryResponse = {
  entity_ids: ["line-4", "stateless"],
  histories: {
    "line-4": {
      entity_type: "facility",
      baseline: {
        state: "running",
        entered_at: new Date((START - 600) * 1_000).toISOString(),
      },
      transitions: [
        {
          id: "transition-1",
          from_state: "running",
          to_state: "stuck",
          entered_at: new Date((START + 600) * 1_000).toISOString(),
          actor_kind: "operation",
          operation_run_id: "run-1",
        },
      ],
    },
    stateless: {
      entity_type: "facility",
      baseline: null,
      transitions: [],
    },
  },
  catalog: [
    {
      entity_type: "facility",
      state: "running",
      display_name: "Running",
      color: null,
      palette_index: 0,
      undeclared: false,
      dwell_thresholds: { steady: 300, stale: 900, stuck: 1_800 },
    },
    {
      entity_type: "facility",
      state: "stuck",
      display_name: "Stuck",
      color: "#ef4444",
      palette_index: 1,
      undeclared: false,
      dwell_thresholds: { steady: 60, stale: 120, stuck: 180 },
    },
  ],
  start: new Date(START * 1_000).toISOString(),
  end: new Date((START + 3_600) * 1_000).toISOString(),
  event_cap: 100_000,
};

describe("geographic object-state replay", () => {
  it("derives baseline state and dwell at the left edge", () => {
    const result = deriveGeoObjectStates(RESPONSE, START);
    expect(result.states["line-4"]).toEqual({
      entity_type: "facility",
      state: "running",
      dwell_band: "steady",
    });
    expect(result.statelessCount).toBe(1);
    expect(result.legend).toMatchObject([
      { state: "running", display_name: "Running", count: 1 },
    ]);
  });

  it("changes state only after the transition and advances its own dwell", () => {
    expect(
      deriveGeoObjectStates(RESPONSE, START + 599).states["line-4"]?.state,
    ).toBe("running");
    expect(
      deriveGeoObjectStates(RESPONSE, START + 720).states["line-4"],
    ).toMatchObject({ state: "stuck", dwell_band: "stale" });
  });

  it("colors an implicit initial state without inventing dwell age", () => {
    const response: ObjectStateHistoryResponse = {
      ...RESPONSE,
      entity_ids: ["legacy-line"],
      histories: {
        "legacy-line": {
          entity_type: "facility",
          baseline: { state: "running", entered_at: null },
          transitions: [],
        },
      },
    };

    const result = deriveGeoObjectStates(response, START + 10_000);
    expect(result.states["legacy-line"]).toEqual({
      entity_type: "facility",
      state: "running",
      dwell_band: "fresh",
    });
    expect(result.statelessCount).toBe(0);
  });

  it("indexes transitions and dwell thresholds as the only render changes", () => {
    expect(geoObjectStateChangeInstants(RESPONSE)).toEqual([
      START + 300,
      START + 600,
      START + 660,
      START + 720,
      START + 780,
    ]);
  });
});
