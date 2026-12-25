import { describe, expect, it } from "vitest";
import { EDGE_TINT_ALPHA, GRAPH_PALETTE } from "../src/colors.ts";
import { buildWindowScene, defaultNodeRadius } from "../src/scene.ts";
import type { GraphWindow } from "../src/streaming/source.ts";

function triangle(): GraphWindow {
  return {
    nodeCount: 3,
    ids: Uint32Array.from([7, 8, 9]),
    positions: Float32Array.from([0, 0, 10, 0, 0, 10]),
    categories: Uint16Array.from([0, 1, 2]),
    edgeCount: 3,
    edges: Uint32Array.from([0, 1, 1, 2, 2, 0]),
    hasMore: false,
  };
}

describe("buildWindowScene", () => {
  it("lays positions out as xyz and derives radii from degree", () => {
    const scene = buildWindowScene(triangle());
    expect([...scene.nodePositions]).toEqual([0, 0, 0, 10, 0, 0, 0, 10, 0]);
    expect([...scene.nodeDegree]).toEqual([2, 2, 2]);
    expect(scene.nodeRadii[0]).toBeCloseTo(defaultNodeRadius(2));
  });

  it("colors by category and tints edges by their source", () => {
    const scene = buildWindowScene(triangle());
    expect([...scene.nodeFillColors.subarray(4, 8)]).toEqual(GRAPH_PALETTE[1]);
    expect([...scene.edgeColors.subarray(0, 4)]).toEqual([
      ...GRAPH_PALETTE[0].slice(0, 3),
      EDGE_TINT_ALPHA,
    ]);
    expect([...scene.edgeSourcePositions.subarray(3, 6)]).toEqual([10, 0, 0]);
  });

  it("keeps explicit colors and radii over the defaults", () => {
    const window = triangle();
    window.colors = Uint8Array.from([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]);
    window.radii = Float32Array.from([4, 5, 6]);
    const scene = buildWindowScene(window);
    expect([...scene.nodeFillColors.subarray(8, 12)]).toEqual([9, 10, 11, 12]);
    expect([...scene.nodeRadii]).toEqual([4, 5, 6]);
  });

  it("skips edges whose endpoints are outside the window", () => {
    const window = triangle();
    window.edges = Uint32Array.from([0, 1, 1, 5, 2, 0]);
    const scene = buildWindowScene(window);
    expect(scene.edgeWidths.length).toBe(2);
  });
});
