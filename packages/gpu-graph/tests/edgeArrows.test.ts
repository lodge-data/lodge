import { describe, expect, it } from "vitest";

import {
  buildArrowTriangles,
  edgeArrowWorldLength,
} from "../src/edgeArrows.ts";

// Arrow length for a set of edges, as the layer factories compute it.
function arrowLenFor(
  source: Float32Array,
  target: Float32Array,
  count: number,
): number {
  return edgeArrowWorldLength(source, target, count);
}

// Signed area of a triangle; > 0 is counter-clockwise winding.
function signedArea(poly: number[][]): number {
  const [a, b, c] = poly;
  return ((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2;
}

function centroid(poly: number[][]): [number, number] {
  return [
    (poly[0][0] + poly[1][0] + poly[2][0]) / 3,
    (poly[0][1] + poly[1][1] + poly[2][1]) / 3,
  ];
}

describe("buildArrowTriangles", () => {
  const colors = new Uint8ClampedArray([10, 20, 30, 255, 40, 50, 60, 255]);

  it("puts the tip toward the target, ahead of the base, for each edge", () => {
    // Edge 0: (0,0) -> (100,0) points +x. Edge 1: (0,0) -> (0,100) points +y.
    const source = new Float32Array([0, 0, 0, 0, 0, 0]);
    const target = new Float32Array([100, 0, 0, 0, 100, 0]);
    const tris = buildArrowTriangles(
      source,
      target,
      colors,
      2,
      arrowLenFor(source, target, 2),
    );
    expect(tris).toHaveLength(2);

    // Edge 0 tip is the vertex with the largest x, and it leads the base (which
    // sits back toward the source at smaller x).
    const tip0 = tris[0].polygon[0];
    const base0x = (tris[0].polygon[1][0] + tris[0].polygon[2][0]) / 2;
    expect(tip0[0]).toBeGreaterThan(base0x);
    expect(tip0[1]).toBeCloseTo(0);

    // Edge 1 tip leads along +y.
    const tip1 = tris[1].polygon[0];
    const base1y = (tris[1].polygon[1][1] + tris[1].polygon[2][1]) / 2;
    expect(tip1[1]).toBeGreaterThan(base1y);
    expect(tip1[0]).toBeCloseTo(0);
  });

  it("places the whole arrow near the target end of the edge", () => {
    const source = new Float32Array([0, 0, 0]);
    const target = new Float32Array([100, 0, 0]);
    const [tri] = buildArrowTriangles(
      source,
      target,
      colors,
      1,
      arrowLenFor(source, target, 1),
    );
    const [cx] = centroid(tri.polygon);
    // Centroid is past the midpoint, on the target side.
    expect(cx).toBeGreaterThan(50);
    // Tip does not overshoot the target node.
    expect(tri.polygon[0][0]).toBeLessThanOrEqual(100);
  });

  it("carries the per-edge colour", () => {
    const source = new Float32Array([0, 0, 0, 0, 0, 0]);
    const target = new Float32Array([100, 0, 0, 0, 100, 0]);
    const tris = buildArrowTriangles(
      source,
      target,
      colors,
      2,
      arrowLenFor(source, target, 2),
    );
    expect(tris[0].fillColor).toEqual([10, 20, 30, 255]);
    expect(tris[1].fillColor).toEqual([40, 50, 60, 255]);
  });

  it("forms a non-degenerate triangle", () => {
    const source = new Float32Array([0, 0, 0]);
    const target = new Float32Array([100, 0, 0]);
    const [tri] = buildArrowTriangles(
      source,
      target,
      colors,
      1,
      arrowLenFor(source, target, 1),
    );
    expect(Math.abs(signedArea(tri.polygon))).toBeGreaterThan(0);
  });

  it("skips zero-length edges without dividing by zero", () => {
    const source = new Float32Array([5, 5, 0]);
    const target = new Float32Array([5, 5, 0]);
    expect(
      buildArrowTriangles(
        source,
        target,
        colors,
        1,
        arrowLenFor(source, target, 1),
      ),
    ).toEqual([]);
  });
});

describe("hub-and-spoke proportionality", () => {
  it("caps arrow length at a small multiple of the median node radius", () => {
    // 4 short spokes (length 10) in a graph whose stats would otherwise be
    // dominated by long-range edges (length 1000).
    const src = new Float32Array([0, 0, 0, 0, 0, 0, 0, 0, 0, 500, 0, 0]);
    const tgt = new Float32Array([10, 0, 0, 0, 10, 0, -10, 0, 0, 1500, 0, 0]);
    const radii = new Float32Array([2, 2, 2, 2]);
    const len = edgeArrowWorldLength(src, tgt, 4, radii);
    // Node-radius cap: 2 * 2.5 = 5, never edge-scale blobs around the hub.
    expect(len).toBeLessThanOrEqual(5);
    expect(len).toBeGreaterThan(0);
  });

  it("skips arrows on edges shorter than the readable minimum", () => {
    const src = new Float32Array([0, 0, 0]);
    const tgt = new Float32Array([1, 0, 0]);
    const colors = new Uint8ClampedArray([255, 255, 255, 255]);
    // Arrow of length 1 needs an edge of at least 1.6.
    expect(buildArrowTriangles(src, tgt, colors, 1, 1)).toHaveLength(0);
  });
});
