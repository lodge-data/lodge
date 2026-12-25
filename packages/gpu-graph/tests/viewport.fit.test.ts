/**
 * Fitting must not stretch a small subset across the viewport.
 *
 * Filling 82% of the canvas with whatever is drawn is right for a graph and
 * wrong for a handful of nodes: focusing two connected nodes flung them to
 * opposite edges with five hundred pixels of nothing between, which reads as a
 * layout problem rather than as the two-node graph it is.
 *
 * A node's drawn radius is clamped at NODE_RADIUS_MAX_PX, so past the point
 * where the largest node has reached it, zooming grows only the gaps.
 */

import { describe, expect, it } from "vitest";

import { NODE_RADIUS_MAX_PX } from "../src/layers.ts";
import { fitViewState, fitZoomCap } from "../src/viewport.ts";

const SIZE = { width: 1200, height: 800 };

describe("fitZoomCap", () => {
  it("stops where the largest node reaches its drawn maximum", () => {
    // At this zoom a radius-4 node draws at exactly NODE_RADIUS_MAX_PX.
    expect(2 ** fitZoomCap(4) * 4).toBeCloseTo(NODE_RADIUS_MAX_PX);
  });

  it("caps a graph of large nodes sooner than one of small nodes", () => {
    expect(fitZoomCap(20)).toBeLessThan(fitZoomCap(2));
  });

  it("does not cap a set with no drawn radius", () => {
    expect(fitZoomCap(0)).toBe(Number.POSITIVE_INFINITY);
  });
});

describe("fitViewState", () => {
  it("keeps a two-node subset off the edges of the viewport", () => {
    // The reported case: two connected nodes, close together in the layout,
    // fitted to the full canvas.
    const bounds = { minX: 0, minY: 0, maxX: 30, maxY: 30 };
    const capped = fitViewState(bounds, SIZE, { maxZoom: fitZoomCap(4) });
    const uncapped = fitViewState(bounds, SIZE);

    expect(capped.zoom).toBeLessThan(uncapped.zoom);
    // Their on-screen separation must be a fraction of the viewport, not all
    // of it: 30 world units at the capped scale.
    expect(30 * 2 ** capped.zoom).toBeLessThan(SIZE.height / 2);
  });

  it("still frames a graph too large to over-zoom", () => {
    // The cap can only pull the camera BACK, so a real graph fits exactly as
    // it did before. This is the case the cap must not touch.
    const bounds = { minX: -5000, minY: -5000, maxX: 5000, maxY: 5000 };

    expect(fitViewState(bounds, SIZE, { maxZoom: fitZoomCap(4) })).toEqual(
      fitViewState(bounds, SIZE),
    );
  });

  it("centres on the subset either way", () => {
    const bounds = { minX: 10, minY: 20, maxX: 40, maxY: 60 };
    const fitted = fitViewState(bounds, SIZE, { maxZoom: fitZoomCap(4) });

    expect(fitted.target).toEqual([25, 40, 0]);
  });
});
