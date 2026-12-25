import { describe, expect, it } from "vitest";

import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import {
  GEO_IN_BBOX_COUNT_CAP,
  geoPlacementSummary,
  geoWindowPendingFor,
  reasonsSumMatches,
} from "./geoPlacementSummary";

function graph(
  overrides: Partial<PackedNetworkBinaryGraph>,
): PackedNetworkBinaryGraph {
  return {
    nodeCount: 0,
    edgeCount: 0,
    meta: {} as PackedNetworkBinaryGraph["meta"],
    entityTypes: [],
    relationshipTypes: [],
    interactionReady: true,
    coordinateSpace: "lnglat",
    arrays: {} as PackedNetworkBinaryGraph["arrays"],
    nodeIdAt: (index) => String(index),
    nodeIndexOf: () => undefined,
    nodeLabelAt: (index) => String(index),
    entityTypeAt: () => "entity",
    edgeIdAt: (index) => String(index),
    ...overrides,
  };
}

describe("geoPlacementSummary", () => {
  it("distinguishes no binding from bindings that placed nothing", () => {
    // No header block at all is the same statement as a zeroed one: nothing
    // in this project is geo-bound.
    expect(geoPlacementSummary(graph({})).state).toBe("no_binding");
    expect(
      geoPlacementSummary(
        graph({ geoPlacement: { placed: 0, unplaceable: 0 } }),
      ).state,
    ).toBe("no_binding");
    expect(
      geoPlacementSummary(
        graph({ geoPlacement: { placed: 0, unplaceable: 1204 } }),
      ).state,
    ).toBe("nothing_placed");
  });

  it("reports an empty viewport separately from an empty project", () => {
    const summary = geoPlacementSummary(
      graph({
        nodeCount: 0,
        geoPlacement: { placed: 500, unplaceable: 0 },
        inBboxPlacedCount: 0,
      }),
    );
    expect(summary.state).toBe("empty_viewport");
  });

  it("names both the in-view sample and the project-wide split", () => {
    const summary = geoPlacementSummary(
      graph({
        nodeCount: 5_000,
        geoPlacement: { placed: 41_203, unplaceable: 1_204 },
        inBboxPlacedCount: 12_000,
      }),
    );
    expect(summary.state).toBe("ready");
    expect(summary.sampled).toBe(true);
    expect(summary.headline).toContain("5,000");
    expect(summary.headline).toContain("12,000");
    expect(summary.headline).toContain("41,203");
    expect(summary.headline).toContain("42,407");
  });

  it("says so when the whole viewport was drawn", () => {
    const summary = geoPlacementSummary(
      graph({
        nodeCount: 120,
        geoPlacement: { placed: 120, unplaceable: 0 },
        inBboxPlacedCount: 120,
      }),
    );
    expect(summary.sampled).toBe(false);
    expect(summary.headline).toContain("all 120");
  });

  it("reports a capped in-view probe as a lower bound, not as a figure", () => {
    // The server stops counting one row past the cap, so this is what a
    // continental viewport over a million placed facilities looks like.
    const summary = geoPlacementSummary(
      graph({
        nodeCount: 5_000,
        geoPlacement: { placed: 1_000_000, unplaceable: 0 },
        inBboxPlacedCount: GEO_IN_BBOX_COUNT_CAP + 1,
      }),
    );
    expect(summary.inViewportCapped).toBe(true);
    expect(summary.sampled).toBe(true);
    expect(summary.headline).toContain("200,000+");
    // The cap plus one must never surface as a count of its own.
    expect(summary.headline).not.toContain("200,001");
  });

  it("reports a probe that stopped exactly at the cap as exact", () => {
    // Reading one row past the cap is what keeps these two distinguishable.
    const summary = geoPlacementSummary(
      graph({
        nodeCount: 5_000,
        geoPlacement: { placed: 200_000, unplaceable: 0 },
        inBboxPlacedCount: GEO_IN_BBOX_COUNT_CAP,
      }),
    );
    expect(summary.inViewportCapped).toBe(false);
    expect(summary.headline).toContain("200,000");
    expect(summary.headline).not.toContain("200,000+");
  });

  it("orders the reason breakdown by size and names a fix for each", () => {
    const summary = geoPlacementSummary(
      graph({
        nodeCount: 10,
        geoPlacement: {
          placed: 10,
          unplaceable: 9,
          byReason: { non_numeric: 2, missing_property: 6, unplaced: 1 },
        },
      }),
    );
    expect(summary.reasons.map((row) => row.reason)).toEqual([
      "missing_property",
      "non_numeric",
      "unplaced",
    ]);
    expect(summary.reasons.every((row) => row.fix.length > 0)).toBe(true);
    expect(reasonsSumMatches(summary)).toBe(true);
  });

  it("flags a breakdown that does not account for the total", () => {
    const summary = geoPlacementSummary(
      graph({
        nodeCount: 10,
        geoPlacement: {
          placed: 10,
          unplaceable: 9,
          byReason: { non_numeric: 2 },
        },
      }),
    );
    expect(reasonsSumMatches(summary)).toBe(false);
  });

  it("does not present a breakdown the artifact never carried", () => {
    const summary = geoPlacementSummary(
      graph({ nodeCount: 10, geoPlacement: { placed: 10, unplaceable: 9 } }),
    );
    expect(summary.reasonsAvailable).toBe(false);
    expect(summary.reasons).toEqual([]);
    expect(reasonsSumMatches(summary)).toBe(false);
  });
});

describe("a window in flight for another viewport", () => {
  // The recorded failure: zoom out from a street-level view over 22,274 placed
  // entities. The pane keeps the previous window drawn, because panning must
  // never blank the map -- but it kept the previous window's NUMBERS too, and
  // spent five seconds stating "Showing all 84 placed entities in view" about
  // a camera the operator had already left. Slow reading as broken.
  const zoomedIn = graph({
    nodeCount: 84,
    inBboxPlacedCount: 84,
    geoPlacement: { placed: 22274, unplaceable: 81090, byReason: {} },
  });

  it("stops claiming the drawn nodes are everything in view", () => {
    const settled = geoPlacementSummary(zoomedIn);
    expect(settled.headline).toContain("Showing all 84");

    const loading = geoPlacementSummary(zoomedIn, { pending: true });
    expect(loading.pending).toBe(true);
    expect(loading.headline).not.toContain("Showing all");
    expect(loading.headline).not.toContain("84");
    expect(loading.headline).toContain("Loading this view");
  });

  it("still reports the project-wide totals, which do not depend on the camera", () => {
    // These are a property of the ontology, not of the viewport, so blanking
    // them would trade a wrong number for no number.
    const loading = geoPlacementSummary(zoomedIn, { pending: true });
    expect(loading.headline).toContain("22,274");
    expect(loading.headline).toContain("103,364");
    expect(loading.placed).toBe(22274);
    expect(loading.placeable).toBe(103364);
  });

  it("does not dress up 'nothing is bound' as loading", () => {
    // Pending is about the viewport. A project with no binding has nothing to
    // load and telling the operator to wait would be a lie in the other
    // direction.
    const unbound = geoPlacementSummary(graph({}), { pending: true });
    expect(unbound.state).toBe("no_binding");
    expect(unbound.headline).toContain("declares a geographic binding");

    const nothingPlaced = geoPlacementSummary(
      graph({ geoPlacement: { placed: 0, unplaceable: 40, byReason: {} } }),
      { pending: true },
    );
    expect(nothingPlaced.state).toBe("nothing_placed");
    expect(nothingPlaced.headline).toContain("0 of 40");
  });

  it("defaults to settled, so every existing caller is unchanged", () => {
    expect(geoPlacementSummary(zoomedIn, {}).pending).toBe(false);
    expect(geoPlacementSummary(zoomedIn).pending).toBe(false);
  });
});

describe("geoWindowPendingFor", () => {
  // The two ways to get this wrong are both silent, which is why it is a
  // function rather than an inline condition.
  it("is pending only when the drawn artifact is for another camera", () => {
    expect(geoWindowPendingFor("tile-a", "tile-b")).toBe(true);
    expect(geoWindowPendingFor("tile-a", "tile-a")).toBe(false);
  });

  it("is not pending when a projection retry re-asks for the drawn viewport", () => {
    // scheduleRetry nulls the memo key and re-requests the SAME bounds while a
    // projection prepares. Calling that "loading this view" would replace an
    // accurate "showing all N in view" with a vague line for the whole
    // backoff -- the mirror of the bug this flag exists to fix.
    const served = "project|filters|tile-x|lnglat|";
    expect(geoWindowPendingFor(served, served)).toBe(false);
  });

  it("is not pending when nothing is drawn yet", () => {
    // A pane with no artifact shows the spinner instead, and has no stale
    // counts to qualify.
    expect(geoWindowPendingFor(null, "tile-a")).toBe(false);
  });
});
