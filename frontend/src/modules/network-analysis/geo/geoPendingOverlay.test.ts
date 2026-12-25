import { describe, expect, it } from "vitest";

import { geoPendingOverlay } from "./geoPendingOverlay";

const BUILDING = { spinner: false, missing: true };

describe("geoPendingOverlay", () => {
  it("shows the building notice through every kind of status poll", () => {
    const answers = [
      // "Still building": no graph, with and without a poll in flight.
      geoPendingOverlay({ graphNodeCount: null, loading: true, preparing: true }),
      geoPendingOverlay({ graphNodeCount: null, loading: false, preparing: true }),
      // A stale answer that arrived as a graph with no nodes yet.
      geoPendingOverlay({ graphNodeCount: 0, loading: true, preparing: true }),
      geoPendingOverlay({ graphNodeCount: 0, loading: false, preparing: true }),
    ];

    for (const answer of answers) expect(answer).toEqual(BUILDING);
  });

  it("shows a bare spinner only for a first load that is not a build", () => {
    expect(geoPendingOverlay({ graphNodeCount: null, loading: true, preparing: false })).toEqual({
      spinner: true,
      missing: false,
    });
    expect(geoPendingOverlay({ graphNodeCount: null, loading: false, preparing: false })).toEqual({
      spinner: false,
      missing: true,
    });
  });

  it("leaves a finished empty graph to the placement notices", () => {
    expect(geoPendingOverlay({ graphNodeCount: 0, loading: false, preparing: false })).toEqual({
      spinner: false,
      missing: false,
    });
  });

  it("covers nothing once records are drawn, even while a rebuild runs", () => {
    expect(geoPendingOverlay({ graphNodeCount: 12, loading: true, preparing: true })).toEqual({
      spinner: false,
      missing: false,
    });
  });
});
