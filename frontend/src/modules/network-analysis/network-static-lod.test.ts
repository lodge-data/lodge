import { describe, expect, it } from "vitest";
import {
  boundsArea,
  computePointBounds,
  isNodeDrawn,
  lodRankBudget,
  pointInViewport,
} from "./network-static-lod";

describe("computePointBounds", () => {
  it("returns the axis-aligned extent of positioned points", () => {
    expect(
      computePointBounds([
        { x: 1, y: 2 },
        { x: -3, y: 5 },
        { x: 4, y: -1 },
      ]),
    ).toEqual({ minX: -3, minY: -1, maxX: 4, maxY: 5 });
  });

  it("ignores points without finite coordinates and returns null when empty", () => {
    expect(
      computePointBounds([{ x: 1 }, { y: 2 }, { x: NaN, y: 0 }]),
    ).toBeNull();
    expect(computePointBounds([])).toBeNull();
  });
});

describe("boundsArea", () => {
  it("is the rectangle area, and zero for a null or degenerate rect", () => {
    expect(boundsArea({ minX: 0, minY: 0, maxX: 4, maxY: 3 })).toBe(12);
    expect(boundsArea(null)).toBe(0);
    expect(boundsArea({ minX: 2, minY: 2, maxX: 2, maxY: 9 })).toBe(0);
  });
});

describe("lodRankBudget", () => {
  it("draws the whole graph when it is smaller than the target", () => {
    expect(lodRankBudget(100, 100, 2000, 500)).toBe(500);
  });

  it("caps at the target when the whole graph is in view (zoomed out)", () => {
    // viewArea === graphArea => coverage 1 => budget === target
    expect(lodRankBudget(1000, 1000, 2000, 15000)).toBe(2000);
  });

  it("grows the budget as the viewport shrinks (zoomed in)", () => {
    // Viewport covers a quarter of the graph => 4x the target.
    expect(lodRankBudget(1000, 250, 2000, 15000)).toBe(8000);
    // A tenth of the graph => 10x the target, clamped to the total node count.
    expect(lodRankBudget(1000, 100, 2000, 15000)).toBe(15000);
  });

  it("degrades to the target when areas are unknown", () => {
    expect(lodRankBudget(0, 0, 2000, 15000)).toBe(2000);
  });
});

describe("pointInViewport", () => {
  const viewport = { minX: 0, minY: 0, maxX: 10, maxY: 10 };

  it("includes points inside the padded rect and excludes those outside", () => {
    expect(pointInViewport({ x: 5, y: 5 }, viewport, 0)).toBe(true);
    expect(pointInViewport({ x: -0.5, y: 5 }, viewport, 1)).toBe(true);
    expect(pointInViewport({ x: -2, y: 5 }, viewport, 1)).toBe(false);
    expect(pointInViewport({ x: 5 }, viewport, 1)).toBe(false);
  });
});

describe("isNodeDrawn", () => {
  const viewport = { minX: 0, minY: 0, maxX: 10, maxY: 10 };

  it("culls nodes whose rank exceeds the budget", () => {
    expect(isNodeDrawn({ x: 5, y: 5, lod_rank: 50 }, viewport, 100, 0)).toBe(
      true,
    );
    expect(isNodeDrawn({ x: 5, y: 5, lod_rank: 100 }, viewport, 100, 0)).toBe(
      false,
    );
  });

  it("culls in-budget nodes that fall outside the viewport", () => {
    expect(isNodeDrawn({ x: 50, y: 50, lod_rank: 1 }, viewport, 100, 0)).toBe(
      false,
    );
  });

  it("falls back to rank-only culling before the first zoom (null viewport)", () => {
    expect(isNodeDrawn({ x: 999, y: 999, lod_rank: 1 }, null, 100, 0)).toBe(
      true,
    );
    expect(isNodeDrawn({ x: 999, y: 999, lod_rank: 100 }, null, 100, 0)).toBe(
      false,
    );
  });
});
