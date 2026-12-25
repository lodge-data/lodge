/**
 * Compaction, through the scene builder rather than in isolation.
 *
 * The transform has its own tests; this pins the wiring, which is where the
 * value is: positions, bounds and the edge buffers all have to come out of one
 * compacted coordinate set, or the camera frames the space the subset used to
 * occupy and the edges are drawn to where the nodes used to be.
 */

import { describe, expect, it } from "vitest";

import { buildPackedBinaryGpuScene } from "./binaryGpuPackedScene";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import { SUBSET_COMPACTION_MAX_NODES } from "./subsetCompaction";

/** A packed artifact whose nodes sit on a line, far apart. */
function packedGraph(count: number, stride: number): PackedNetworkBinaryGraph {
  const nodeX = new Float32Array(count);
  const nodeY = new Float32Array(count);
  for (let i = 0; i < count; i += 1) {
    nodeX[i] = i * stride;
    nodeY[i] = 0;
  }
  const ids = Array.from({ length: count }, (_, i) => `n${i}`);
  return {
    nodeCount: count,
    edgeCount: 0,
    interactionReady: true,
    coordinateSpace: "layout",
    entityTypes: ["entity"],
    nodeIdAt: (i: number) => ids[i]!,
    nodeIndexOf: (id: string) => ids.indexOf(id),
    nodeLabelAt: (i: number) => ids[i]!,
    entityTypeAt: () => "entity",
    metricMax: { pagerank: 1 },
    arrays: {
      nodeX,
      nodeY,
      nodeDegree: new Uint32Array(count),
      nodePagerank: new Float32Array(count).fill(1),
      nodeBetweenness: new Float32Array(count),
      nodeMentionCount: new Uint32Array(count).fill(1),
      nodeEntityTypeCode: new Uint8Array(count),
      nodeCommunity: new Int32Array(count),
      nodeColorCode: new Uint8Array(count),
      nodeColorValue: new Float32Array(count),
      nodeValidFrom: new Float64Array(0),
      nodeValidTo: new Float64Array(0),
      edgeSourceIndex: new Int32Array(0),
      edgeTargetIndex: new Int32Array(0),
      edgeValidFrom: new Float64Array(0),
      edgeValidTo: new Float64Array(0),
    },
  } as unknown as PackedNetworkBinaryGraph;
}

const extent = (scene: { bounds: { minX: number; maxX: number } }) =>
  scene.bounds.maxX - scene.bounds.minX;

describe("subset compaction through the scene builder", () => {
  it("pulls a sparse subset in", () => {
    // Ten nodes ten thousand units apart: the filtered-down case, where the
    // survivors kept coordinates from when their neighbours still existed.
    const scene = buildPackedBinaryGpuScene({
      graph: packedGraph(10, 10_000),
      edgeLodLimit: null,
    });

    expect(extent(scene)).toBeLessThan(9 * 10_000);
  });

  it("leaves an already-dense subset alone", () => {
    // Nothing here is a void, so nothing should move: compaction must not be
    // a blanket rescale.
    const graph = packedGraph(10, 1);
    const scene = buildPackedBinaryGpuScene({ graph, edgeLodLimit: null });

    expect(extent(scene)).toBeCloseTo(9);
  });

  it("keeps the subset's order and direction", () => {
    // The shape claim: compaction may move nodes closer, never past each
    // other, so the arrangement an operator was reading survives.
    const scene = buildPackedBinaryGpuScene({
      graph: packedGraph(8, 5_000),
      edgeLodLimit: null,
    });

    for (let i = 1; i < 8; i += 1) {
      expect(scene.nodePositions[i * 3]!).toBeGreaterThan(
        scene.nodePositions[(i - 1) * 3]!,
      );
    }
  });

  it("leaves a whole graph untouched", () => {
    // Above the subset bound the arrangement IS the thing being read, and the
    // extra passes must stay off the large-graph path.
    const count = SUBSET_COMPACTION_MAX_NODES + 1;
    const scene = buildPackedBinaryGpuScene({
      graph: packedGraph(count, 1_000),
      edgeLodLimit: null,
    });

    expect(extent(scene)).toBeCloseTo((count - 1) * 1_000);
  });

  it("still compacts when a dragged node is not in the current subset", () => {
    // The guard used to be "any override at all", so one drag switched
    // compaction off for every subset drawn afterwards -- including subsets
    // containing none of the dragged nodes. A placement nobody can see says
    // nothing about the view being drawn.
    const graph = packedGraph(10, 10_000);
    const hiddenIds = new Set(["n9"]);
    const positionOverrides = new Map<string, [number, number]>([
      ["n9", [123_456, 123_456]],
    ]);
    const scene = buildPackedBinaryGpuScene({
      graph,
      edgeLodLimit: null,
      hiddenIds,
      positionOverrides,
    });

    expect(extent(scene)).toBeLessThan(8 * 10_000);
  });

  it("leaves a subset alone when one of its own nodes was placed by hand", () => {
    // The case the guard is actually for: a node someone dragged INTO this
    // view must not be moved out from under them.
    const graph = packedGraph(10, 10_000);
    const positionOverrides = new Map<string, [number, number]>([
      ["n3", [30_000, 0]],
    ]);
    const scene = buildPackedBinaryGpuScene({
      graph,
      edgeLodLimit: null,
      positionOverrides,
    });

    expect(extent(scene)).toBeCloseTo(9 * 10_000);
  });

  it("frames the compacted subset, not the space it used to occupy", () => {
    // Bounds feed the camera fit, so they have to be rebuilt from the
    // compacted coordinates rather than carried over from the first pass.
    const scene = buildPackedBinaryGpuScene({
      graph: packedGraph(6, 8_000),
      edgeLodLimit: null,
    });
    const positions = Array.from({ length: 6 }, (_, i) =>
      scene.nodePositions[i * 3],
    ) as number[];

    expect(scene.bounds.minX).toBeCloseTo(Math.min(...positions));
    expect(scene.bounds.maxX).toBeCloseTo(Math.max(...positions));
  });
});

it("dims unselected packed nodes and restores them when selection clears", () => {
  const graph = packedGraph(2, 100);
  const normal = buildPackedBinaryGpuScene({ graph });
  const picked = buildPackedBinaryGpuScene({ graph, selectedNodeId: "n0", spotlightKeys: new Set(["other"]) });
  expect(Array.from(picked.nodeFillColors.slice(0, 4))).toEqual([0, 229, 255, 255]);
  expect(picked.nodeFillColors[7]).toBeLessThan(normal.nodeFillColors[7]);
  expect(buildPackedBinaryGpuScene({ graph }).nodeFillColors).toEqual(normal.nodeFillColors);
});
