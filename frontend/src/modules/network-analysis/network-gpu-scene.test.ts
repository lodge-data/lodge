import { describe, expect, it } from "vitest";
import {
  boundsOfNodes,
  DEFAULT_GPU_GRAPH_SPACING_SCALE,
} from "./network-gpu-scene";
import type { GraphNode } from "./types";
import {
  parseCssColor,
  viewportBoundsFromState,
  viewportBoundsSimilar,
} from "@lodge-labs/gpu-graph";

function node(x: number, y: number): GraphNode {
  return {
    id: `${x},${y}`,
    label: "n",
    entity_type: "thing",
    mention_count: 1,
    source_document_count: 0,
    metrics: { degree: 0, pagerank: 0, betweenness: 0, community: 0 },
    x,
    y,
  };
}

describe("viewportBoundsFromState", () => {
  it("renders at identity spacing so bounds equal projection coordinates", () => {
    // Identity is what lets the visible bounds map straight to a backend bbox
    // without per-window unscaling (which would drift with the scene center).
    expect(DEFAULT_GPU_GRAPH_SPACING_SCALE).toBe(1);
  });

  it("maps a centered, unzoomed viewport to half-extent bounds", () => {
    const bounds = viewportBoundsFromState(
      { target: [0, 0, 0], zoom: 0 },
      { width: 100, height: 80 },
    );
    expect(bounds).toEqual({ minX: -50, maxX: 50, minY: -40, maxY: 40 });
  });

  it("shrinks the visible world extent as zoom increases (2^zoom)", () => {
    // zoom 1 -> scale 2 -> half the world is visible per axis.
    const bounds = viewportBoundsFromState(
      { target: [0, 0, 0], zoom: 1 },
      { width: 100, height: 80 },
    );
    expect(bounds).toEqual({ minX: -25, maxX: 25, minY: -20, maxY: 20 });
  });

  it("offsets the bounds by the camera target (pan)", () => {
    const bounds = viewportBoundsFromState(
      { target: [1000, -500, 0], zoom: 0 },
      { width: 200, height: 200 },
    );
    expect(bounds).toEqual({
      minX: 900,
      maxX: 1100,
      minY: -600,
      maxY: -400,
    });
  });
});

describe("viewportBoundsSimilar", () => {
  const base = { minX: 0, minY: 0, maxX: 100, maxY: 100 };

  it("treats an identical viewport as similar (skip refetch)", () => {
    expect(viewportBoundsSimilar(base, base)).toBe(true);
  });

  it("treats sub-pixel jitter as similar", () => {
    expect(
      viewportBoundsSimilar({ minX: 1, minY: 1, maxX: 101, maxY: 101 }, base),
    ).toBe(true);
  });

  it("treats a real zoom-in (half the extent) as different -> stream", () => {
    expect(
      viewportBoundsSimilar({ minX: 25, minY: 25, maxX: 75, maxY: 75 }, base),
    ).toBe(false);
  });

  it("treats a pan to a new area as different -> stream", () => {
    expect(
      viewportBoundsSimilar({ minX: 60, minY: 60, maxX: 160, maxY: 160 }, base),
    ).toBe(false);
  });
});

describe("boundsOfNodes", () => {
  it("returns the bounding box of laid-out node coordinates", () => {
    expect(boundsOfNodes([node(-10, 5), node(20, -3), node(4, 40)])).toEqual({
      minX: -10,
      minY: -3,
      maxX: 20,
      maxY: 40,
    });
  });

  it("returns null when no node has coordinates", () => {
    expect(boundsOfNodes([])).toBeNull();
  });
});

describe("parseCssColor", () => {
  it("falls back for non-string node color values", () => {
    expect(parseCssColor([1, 2, 3], [99, 102, 241, 255])).toEqual([
      99, 102, 241, 255,
    ]);
  });
});
