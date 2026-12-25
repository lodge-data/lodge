import { describe, expect, it } from "vitest";
import { buildHierarchy } from "../src/layout/coarsen.ts";
import { canonicalEdges, splitComponents } from "../src/layout/graph.ts";
import { degreeLodRank, layoutGraph } from "../src/layout/index.ts";
import { sunflowerCenters } from "../src/layout/multilevel.ts";
import { syntheticGraph } from "../src/synthetic.ts";

describe("canonicalEdges", () => {
  it("drops self loops and folds multi-edges into weight", () => {
    const { pairs, weights } = canonicalEdges(4, Uint32Array.from([0, 1, 1, 0, 2, 2, 3, 1]));
    expect([...pairs]).toEqual([0, 1, 1, 3]);
    expect([...weights]).toEqual([2, 1]);
  });
});

describe("splitComponents", () => {
  it("orders components largest first with local indices", () => {
    const canonical = canonicalEdges(6, Uint32Array.from([4, 5, 0, 2, 2, 3]));
    const components = splitComponents(6, canonical);
    expect(components.map((c) => [...c.nodes])).toEqual([[0, 2, 3], [4, 5], [1]]);
    expect([...components[0].pairs]).toEqual([0, 1, 1, 2]);
  });
});

describe("buildHierarchy", () => {
  it("shrinks a hub-and-leaves graph by at least half per rung", () => {
    const leaves = 5000;
    const edges = new Uint32Array(leaves * 2);
    for (let leaf = 0; leaf < leaves; leaf += 1) {
      edges[leaf * 2] = 0;
      edges[leaf * 2 + 1] = leaf + 1;
    }
    const { pairs, weights } = canonicalEdges(leaves + 1, edges);
    const hierarchy = buildHierarchy(leaves + 1, pairs, weights, {
      coarsestNodeLimit: 100,
      maxLevels: 32,
      matchingRounds: 6,
      minShrinkRatio: 0.6,
    });
    expect(hierarchy.coarsestNodeCount).toBeLessThanOrEqual(100);
    for (const level of hierarchy.levels) {
      expect(level.coarseNodeCount).toBeLessThanOrEqual(Math.ceil(level.fineNodeCount * 0.6));
    }
  });
});

describe("degreeLodRank", () => {
  it("ranks by degree, ties by index", () => {
    expect([...degreeLodRank(4, Uint32Array.from([0, 1, 1, 2, 1, 3, 2, 3]))]).toEqual([3, 0, 1, 2]);
  });
});

describe("sunflowerCenters", () => {
  it("puts the largest component at the origin", () => {
    const centers = sunflowerCenters([1000, 10, 10]);
    expect(centers[0]).toBe(0);
    expect(centers[1]).toBe(0);
    expect(Math.hypot(centers[2], centers[3])).toBeGreaterThan(0);
  });
});

describe("layoutGraph", () => {
  it("lays out a multilevel component deterministically with finite coordinates", () => {
    const graph = syntheticGraph({ nodeCount: 4000, seed: 3 });
    const first = layoutGraph(graph.nodeCount, graph.edges);
    const second = layoutGraph(graph.nodeCount, graph.edges);
    expect(first.positions.every(Number.isFinite)).toBe(true);
    expect([...first.positions]).toEqual([...second.positions]);
    expect(first.levelCount).toBeGreaterThan(1);
    // Neighbours end up closer than random pairs: the layout carries structure.
    let edgeDistance = 0;
    for (let edge = 0; edge < graph.edgeCount; edge += 1) {
      const a = graph.edges[edge * 2];
      const b = graph.edges[edge * 2 + 1];
      edgeDistance += Math.hypot(
        first.positions[a * 2] - first.positions[b * 2],
        first.positions[a * 2 + 1] - first.positions[b * 2 + 1],
      );
    }
    let randomDistance = 0;
    for (let pair = 0; pair < graph.edgeCount; pair += 1) {
      const a = (pair * 7919) % graph.nodeCount;
      const b = (pair * 104729 + 13) % graph.nodeCount;
      randomDistance += Math.hypot(
        first.positions[a * 2] - first.positions[b * 2],
        first.positions[a * 2 + 1] - first.positions[b * 2 + 1],
      );
    }
    expect(edgeDistance).toBeLessThan(randomDistance / 4);
  }, 60_000);
});
