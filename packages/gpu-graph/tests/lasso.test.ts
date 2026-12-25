import { describe, expect, it } from "vitest";
import {
  lassoPointsToSvgPath,
  lassoSelectNodeIds,
  lassoSpanPx,
  pointInPolygon,
  shouldStartLasso,
  type LassoCandidate,
  type ScreenPoint,
} from "../src/lasso.ts";

// A 100x100 square lasso from (0,0) to (100,100).
const SQUARE: ScreenPoint[] = [
  [0, 0],
  [100, 0],
  [100, 100],
  [0, 100],
];

describe("pointInPolygon", () => {
  it("includes a point inside the polygon", () => {
    expect(pointInPolygon([50, 50], SQUARE)).toBe(true);
  });
  it("excludes a point outside the polygon", () => {
    expect(pointInPolygon([150, 50], SQUARE)).toBe(false);
  });
  it("returns false for a degenerate (< 3 point) polygon", () => {
    expect(
      pointInPolygon(
        [0, 0],
        [
          [0, 0],
          [1, 1],
        ],
      ),
    ).toBe(false);
  });
});

describe("lassoSelectNodeIds", () => {
  const candidates: LassoCandidate[] = [
    { id: "in", screen: [50, 50] },
    { id: "out", screen: [500, 500] },
    { id: "edge", screen: [105, 50] }, // 5px outside the right edge
  ];

  it("selects exactly the enclosed nodes (pure replace, no merge)", () => {
    expect(lassoSelectNodeIds(candidates, SQUARE)).toEqual(["in"]);
  });

  it("includes near-edge nodes within snapPx", () => {
    // snap of 12px pulls in the node 5px outside the right edge.
    expect(
      lassoSelectNodeIds(candidates, SQUARE, { snapPx: 12 }).sort(),
    ).toEqual(["edge", "in"]);
  });

  it("skips hidden ids even when enclosed", () => {
    expect(
      lassoSelectNodeIds(candidates, SQUARE, { hiddenIds: new Set(["in"]) }),
    ).toEqual([]);
  });

  it("hit-tests the full set regardless of draw order (culled node still selectable)", () => {
    // A node whose position is inside the loop is selected even though a
    // caller might have culled it from drawing; only hiddenIds excludes it.
    const many: LassoCandidate[] = [
      { id: "a", screen: [10, 10] },
      { id: "b", screen: [90, 90] },
    ];
    expect(lassoSelectNodeIds(many, SQUARE).sort()).toEqual(["a", "b"]);
  });

  it("returns nothing for a degenerate polygon", () => {
    expect(lassoSelectNodeIds(candidates, [[0, 0]])).toEqual([]);
  });

  it("skips non-finite node positions", () => {
    const bad: LassoCandidate[] = [{ id: "nan", screen: [Number.NaN, 50] }];
    expect(lassoSelectNodeIds(bad, SQUARE)).toEqual([]);
  });
});

describe("shouldStartLasso", () => {
  it("engages when the lasso toggle is on and the press misses nodes", () => {
    expect(
      shouldStartLasso({
        onNode: false,
        lassoMode: true,
        shiftKey: false,
        button: 0,
      }),
    ).toBe(true);
  });
  it("engages on Shift-drag on empty background", () => {
    expect(
      shouldStartLasso({
        onNode: false,
        lassoMode: false,
        shiftKey: true,
        button: 0,
      }),
    ).toBe(true);
  });
  it("defers to node interaction when the press lands on a node", () => {
    expect(
      shouldStartLasso({
        onNode: true,
        lassoMode: true,
        shiftKey: true,
        button: 0,
      }),
    ).toBe(false);
  });
  it("ignores non-primary buttons", () => {
    expect(
      shouldStartLasso({
        onNode: false,
        lassoMode: true,
        shiftKey: false,
        button: 2,
      }),
    ).toBe(false);
  });
  it("does nothing without the toggle or Shift", () => {
    expect(
      shouldStartLasso({
        onNode: false,
        lassoMode: false,
        shiftKey: false,
        button: 0,
      }),
    ).toBe(false);
  });
});

describe("lassoSpanPx", () => {
  it("measures the longest bounding-box side", () => {
    expect(lassoSpanPx(SQUARE)).toBe(100);
  });
  it("is zero for an empty polygon", () => {
    expect(lassoSpanPx([])).toBe(0);
  });
});

describe("lassoPointsToSvgPath", () => {
  it("builds an open polyline path", () => {
    expect(
      lassoPointsToSvgPath([
        [0, 0],
        [10, 20],
      ]),
    ).toBe("M 0 0 L 10 20");
  });
  it("is empty for no points", () => {
    expect(lassoPointsToSvgPath([])).toBe("");
  });
});
