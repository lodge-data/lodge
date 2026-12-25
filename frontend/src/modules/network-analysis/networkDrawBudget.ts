/**
 * Draw-time viewport node budget (semantic zoom).
 *
 * The pane may hold up to the GPU window ceiling (100K nodes) -- or a full
 * packed projection -- but drawing everything floods the screen at every zoom:
 * an unreadable carpet zoomed out, a wall of circles zoomed in. This module
 * caps what is DRAWN, not what is loaded: at any viewport, only the top
 * ``DRAW_NODE_BUDGET`` most-important nodes inside the visible bounds render.
 * Zoomed out that is the graph's global top set; zooming in re-allocates the
 * whole budget to the region in view, so detail reveals progressively and the
 * screen is never flooded -- a fixed number per window, not a distance rule.
 *
 * Importance comes from the projection's deterministic ``lod_rank`` (lower =
 * more important), the same ordering the backend uses for ranked windows. The
 * value is stable per node/edge rather than a dense global rank, so unrelated
 * component refreshes do not reshuffle existing rows;
 * nodes without one fall back to buffer order. The budget produces a compact
 * sub-scene (same ``BinaryGpuScene`` shape, gathered buffers, remapped edge
 * indices, id lookups that round-trip to the originals), so every downstream
 * consumer -- layers, hub selection, labels, picking, dragging -- is bounded
 * automatically and needs no knowledge of the budget.
 */

import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import type { BinaryGpuScene } from "./binaryGpuScene";
import {
  NODE_RADIUS_MAX_PX,
  NODE_RADIUS_MIN_PX,
  type Size,
  type GraphLabelDatum,
  type ViewportBounds,
} from "@lodge-labs/gpu-graph";
import type { GraphNode } from "./types";

// Most-important nodes drawn per viewport. With rims + log radii, ~3.5K nodes
// is dense-but-readable on a laptop viewport; beyond that clusters remerge
// into carpet.
export const DRAW_NODE_BUDGET = 3_500;

// Second guard: the drawn nodes' total projected screen area may not exceed
// this fraction of the viewport. The count cap governs zoomed out (thousands
// of tiny dots); this governs zoomed in, where even a few hundred clamped-size
// circles would tile the window into a wall. Whichever cap binds first wins,
// and rank priority is preserved either way.
const MAX_NODE_COVERAGE_FRACTION = 0.28;

// Histogram resolution for the rank-threshold selection (two O(n) passes, no
// sort). Ranks can span millions; the bucket width adapts to the max rank.
const RANK_BINS = 4_096;
const CONNECTED_NODE_BUDGET_FRACTION = 0.7;

// World-unit padding on the cull bounds: the packed radius curve tops out at
// ~14.2 world units, so 16 guarantees edge-overlapping discs stay drawn.
const BOUNDS_PAD_WORLD = 16;

export type DrawViewport = Size;

/** Per-node importance ranks aligned with the scene's buffer order. Packed
 *  graphs carry the projection's stable ``lod_rank`` array; plain graphs use
 *  the per-node ``lod_rank`` field; buffer order is the fallback. */
export function sceneNodeRanks(
  nodes: readonly GraphNode[],
  binaryGraph: PackedNetworkBinaryGraph | null | undefined,
  nodeCount: number,
): ArrayLike<number> {
  if (binaryGraph && binaryGraph.nodeCount === nodeCount) {
    return binaryGraph.arrays.nodeLodRank;
  }
  const ranks = new Float64Array(nodeCount);
  for (let index = 0; index < nodeCount; index += 1) {
    const rank = nodes[index]?.lod_rank;
    ranks[index] =
      typeof rank === "number" && Number.isFinite(rank) ? rank : index;
  }
  return ranks;
}

function inBounds(
  positions: Float32Array,
  index: number,
  bounds: ViewportBounds,
): boolean {
  const x = positions[index * 3];
  const y = positions[index * 3 + 1];
  return (
    x >= bounds.minX && x <= bounds.maxX && y >= bounds.minY && y <= bounds.maxY
  );
}

/**
 * Indices of the nodes to draw for this viewport, or ``null`` when everything
 * visible fits both caps (no filtering -- the zero-overhead small-graph
 * path). Two caps, most-important-first either way: a node COUNT budget
 * (governs zoomed out) and a projected screen COVERAGE budget (governs zoomed
 * in, where world-sized radii render huge). ``pinnedIndices``
 * (selection/highlights) are always included on top of the budget so
 * interacting with a node can never make it vanish.
 */
export function selectDrawNodeIndices(
  scene: BinaryGpuScene,
  ranks: ArrayLike<number>,
  rawBounds: ViewportBounds | null,
  pinnedIndices: ReadonlySet<number>,
  budget: number = DRAW_NODE_BUDGET,
  viewport: DrawViewport | null = null,
): Int32Array | null {
  const radii = scene.nodeRadii;
  const positions = scene.nodePositions;
  const nodeCount = scene.nodeCount;
  // Pad the cull bounds by the largest world radius so a node whose disc
  // overlaps the viewport edge (center just outside) doesn't pop during pans.
  const bounds: ViewportBounds | null = rawBounds
    ? {
        minX: rawBounds.minX - BOUNDS_PAD_WORLD,
        minY: rawBounds.minY - BOUNDS_PAD_WORLD,
        maxX: rawBounds.maxX + BOUNDS_PAD_WORLD,
        maxY: rawBounds.maxY + BOUNDS_PAD_WORLD,
      }
    : null;

  // Screen pixels per world unit + the coverage budget in square pixels.
  // Without bounds/viewport (before the first view sync) only the count cap
  // applies.
  const pixelScale =
    bounds && viewport && bounds.maxX > bounds.minX
      ? viewport.width / (bounds.maxX - bounds.minX)
      : null;
  const areaBudget =
    pixelScale !== null && viewport
      ? viewport.width * viewport.height * MAX_NODE_COVERAGE_FRACTION
      : Number.POSITIVE_INFINITY;
  const projectedArea = (index: number): number => {
    if (pixelScale === null) return 0;
    const radiusPx = Math.min(
      NODE_RADIUS_MAX_PX,
      Math.max(NODE_RADIUS_MIN_PX, radii[index] * pixelScale),
    );
    return Math.PI * radiusPx * radiusPx;
  };

  let visible = 0;
  let visibleArea = 0;
  let maxRank = 0;
  for (let index = 0; index < nodeCount; index += 1) {
    if (radii[index] <= 0) continue;
    if (bounds && !inBounds(positions, index, bounds)) continue;
    visible += 1;
    visibleArea += projectedArea(index);
    const rank = ranks[index] ?? index;
    if (rank > maxRank) maxRank = rank;
  }
  if (visible <= budget && visibleArea <= areaBudget) return null;

  // Pass 1: histogram of in-view ranks (count + projected area per bin); walk
  // from most important (lowest rank) until either cap is covered -- that
  // bin's upper edge is the cut.
  const scale = RANK_BINS / (maxRank + 1);
  const histogram = new Int32Array(RANK_BINS);
  const areaHistogram = new Float64Array(RANK_BINS);
  for (let index = 0; index < nodeCount; index += 1) {
    if (radii[index] <= 0) continue;
    if (bounds && !inBounds(positions, index, bounds)) continue;
    const bin = Math.min(
      RANK_BINS - 1,
      Math.floor((ranks[index] ?? index) * scale),
    );
    histogram[bin] += 1;
    areaHistogram[bin] += projectedArea(index);
  }
  let cumulative = 0;
  let cumulativeArea = 0;
  let thresholdBin = RANK_BINS - 1;
  for (let bin = 0; bin < RANK_BINS; bin += 1) {
    cumulative += histogram[bin];
    cumulativeArea += areaHistogram[bin];
    if (cumulative >= budget || cumulativeArea >= areaBudget) {
      thresholdBin = bin;
      break;
    }
  }

  // Pass 2: take everything strictly below the threshold bin (under both caps
  // by construction), then fill the remaining budget from the threshold bin
  // in buffer order (deterministic on rank ties), and append any pinned nodes
  // that missed the cut. Bin membership is recomputed with the SAME floor
  // expression as pass 1, so a rank at a bin edge can never flip sides on
  // float rounding. Allocation: the base fill is provably <= min(visible,
  // budget); pinned nodes (which may sit OUTSIDE the bounds) always fit on
  // top.
  const binOf = (rank: number): number =>
    Math.min(RANK_BINS - 1, Math.floor(rank * scale));
  const selected = new Int32Array(
    Math.min(visible, budget) + pinnedIndices.size,
  );
  let count = 0;
  let selectedArea = 0;
  const chosen = new Set<number>();
  const connectedBudget = Math.floor(budget * CONNECTED_NODE_BUDGET_FRACTION);
  const append = (index: number): boolean => {
    if (chosen.has(index) || radii[index] <= 0) return false;
    if (bounds && !inBounds(positions, index, bounds)) return false;
    const area = projectedArea(index);
    if (count >= budget || selectedArea + area > areaBudget) return false;
    selected[count] = index;
    count += 1;
    selectedArea += area;
    chosen.add(index);
    return true;
  };

  // The edge buffer is already ordered by edge LOD. Reserve most of the node
  // budget for complete endpoints from that ordering before filling by node
  // rank. Sampling nodes and edges independently made sparse graphs render as
  // disconnected dots because almost no sampled edge had both endpoints
  // selected.
  for (
    let edgeIndex = 0;
    edgeIndex < scene.edgeWidths.length && count < connectedBudget;
    edgeIndex += 1
  ) {
    const source = scene.edgeSourceNodeIndices[edgeIndex];
    const target = scene.edgeTargetNodeIndices[edgeIndex];
    if (
      radii[source] <= 0 ||
      radii[target] <= 0 ||
      (bounds &&
        (!inBounds(positions, source, bounds) ||
          !inBounds(positions, target, bounds)))
    ) {
      continue;
    }
    const missing = [source, target].filter((index) => !chosen.has(index));
    if (missing.length === 0 || count + missing.length > connectedBudget) {
      continue;
    }
    const addedArea = missing.reduce(
      (total, index) => total + projectedArea(index),
      0,
    );
    if (selectedArea + addedArea > areaBudget) break;
    for (const index of missing) append(index);
  }
  for (let index = 0; index < nodeCount; index += 1) {
    if (radii[index] <= 0) continue;
    if (bounds && !inBounds(positions, index, bounds)) continue;
    if (
      binOf(ranks[index] ?? index) < thresholdBin &&
      count < budget &&
      selectedArea < areaBudget
    ) {
      append(index);
    }
  }
  for (
    let index = 0;
    index < nodeCount && count < budget && selectedArea < areaBudget;
    index += 1
  ) {
    if (radii[index] <= 0) continue;
    if (bounds && !inBounds(positions, index, bounds)) continue;
    if (binOf(ranks[index] ?? index) === thresholdBin) {
      append(index);
    }
  }
  if (pinnedIndices.size > 0) {
    for (const index of pinnedIndices) {
      if (
        index >= 0 &&
        index < nodeCount &&
        !chosen.has(index) &&
        radii[index] > 0
      ) {
        selected[count] = index;
        count += 1;
      }
    }
  }
  return selected.subarray(0, count);
}

/**
 * A compact ``BinaryGpuScene`` containing only the selected nodes (buffers
 * gathered, edges kept only when BOTH endpoints are drawn, indices remapped).
 * Id lookups round-trip to the original graph so picking, selection overlays,
 * and drag commits keep working on original node ids. ``bounds`` stay the
 * FULL scene's bounds so auto-fit still frames the whole graph.
 */
export function applyDrawBudget(
  scene: BinaryGpuScene,
  selected: Int32Array,
): BinaryGpuScene {
  const drawCount = selected.length;
  const drawIndexByOriginal = new Int32Array(scene.nodeCount).fill(-1);
  for (let drawIndex = 0; drawIndex < drawCount; drawIndex += 1) {
    drawIndexByOriginal[selected[drawIndex]] = drawIndex;
  }

  const nodePositions = new Float32Array(drawCount * 3);
  const nodeRadii = new Float32Array(drawCount);
  const nodeDegree = new Uint32Array(drawCount);
  const nodeFillColors = new Uint8ClampedArray(drawCount * 4);
  const nodeLineColors = new Uint8ClampedArray(drawCount * 4);
  const nodeLineWidths = new Float32Array(drawCount);
  for (let drawIndex = 0; drawIndex < drawCount; drawIndex += 1) {
    const original = selected[drawIndex];
    const src3 = original * 3;
    const dst3 = drawIndex * 3;
    nodePositions[dst3] = scene.nodePositions[src3];
    nodePositions[dst3 + 1] = scene.nodePositions[src3 + 1];
    nodePositions[dst3 + 2] = 0;
    nodeRadii[drawIndex] = scene.nodeRadii[original];
    nodeDegree[drawIndex] = scene.nodeDegree[original] ?? 0;
    nodeLineWidths[drawIndex] = scene.nodeLineWidths[original];
    const src4 = original * 4;
    const dst4 = drawIndex * 4;
    for (let channel = 0; channel < 4; channel += 1) {
      nodeFillColors[dst4 + channel] = scene.nodeFillColors[src4 + channel];
      nodeLineColors[dst4 + channel] = scene.nodeLineColors[src4 + channel];
    }
  }

  const edgeTotal = scene.edgeWidths.length;
  let drawEdgeCount = 0;
  for (let edgeIndex = 0; edgeIndex < edgeTotal; edgeIndex += 1) {
    if (
      drawIndexByOriginal[scene.edgeSourceNodeIndices[edgeIndex]] >= 0 &&
      drawIndexByOriginal[scene.edgeTargetNodeIndices[edgeIndex]] >= 0
    ) {
      drawEdgeCount += 1;
    }
  }
  const edgeSourcePositions = new Float32Array(drawEdgeCount * 3);
  const edgeTargetPositions = new Float32Array(drawEdgeCount * 3);
  const edgeSourceNodeIndices = new Int32Array(drawEdgeCount);
  const edgeTargetNodeIndices = new Int32Array(drawEdgeCount);
  const edgeColors = new Uint8ClampedArray(drawEdgeCount * 4);
  const edgeWidths = new Float32Array(drawEdgeCount);
  let outEdge = 0;
  for (let edgeIndex = 0; edgeIndex < edgeTotal; edgeIndex += 1) {
    const drawSource =
      drawIndexByOriginal[scene.edgeSourceNodeIndices[edgeIndex]];
    const drawTarget =
      drawIndexByOriginal[scene.edgeTargetNodeIndices[edgeIndex]];
    if (drawSource < 0 || drawTarget < 0) continue;
    const src3 = edgeIndex * 3;
    const dst3 = outEdge * 3;
    edgeSourcePositions[dst3] = scene.edgeSourcePositions[src3];
    edgeSourcePositions[dst3 + 1] = scene.edgeSourcePositions[src3 + 1];
    edgeSourcePositions[dst3 + 2] = 0;
    edgeTargetPositions[dst3] = scene.edgeTargetPositions[src3];
    edgeTargetPositions[dst3 + 1] = scene.edgeTargetPositions[src3 + 1];
    edgeTargetPositions[dst3 + 2] = 0;
    edgeSourceNodeIndices[outEdge] = drawSource;
    edgeTargetNodeIndices[outEdge] = drawTarget;
    const src4 = edgeIndex * 4;
    const dst4 = outEdge * 4;
    for (let channel = 0; channel < 4; channel += 1) {
      edgeColors[dst4 + channel] = scene.edgeColors[src4 + channel];
    }
    edgeWidths[outEdge] = scene.edgeWidths[edgeIndex];
    outEdge += 1;
  }

  const labels: GraphLabelDatum[] = [];
  if (scene.labels.length > 0) {
    for (const label of scene.labels) {
      const original = scene.getNodeIndexById(label.id);
      if (original !== undefined && drawIndexByOriginal[original] >= 0) {
        labels.push(label);
      }
    }
  }

  let drawIndexById: Map<string, number> | null = null;
  const getNodeIndexById = (id: string): number | undefined => {
    if (!drawIndexById) {
      drawIndexById = new Map<string, number>();
      for (let drawIndex = 0; drawIndex < drawCount; drawIndex += 1) {
        drawIndexById.set(scene.getNodeId(selected[drawIndex]), drawIndex);
      }
    }
    return drawIndexById.get(id);
  };

  return {
    nodeIds: [],
    nodeCount: drawCount,
    interactionReady: scene.interactionReady,
    getNodeId: (drawIndex: number) =>
      scene.getNodeId(selected[drawIndex] ?? -1),
    getNodeIndexById,
    getNodeLabel: (drawIndex: number) =>
      scene.getNodeLabel(selected[drawIndex] ?? -1),
    getNodeEntityType: (drawIndex: number) =>
      scene.getNodeEntityType(selected[drawIndex] ?? -1),
    nodeIndexById: new Map(),
    nodePositions,
    nodeRadii,
    nodeDegree,
    nodeFillColors,
    nodeLineColors,
    nodeLineWidths,
    edgeSourcePositions,
    edgeTargetPositions,
    edgeSourceNodeIndices,
    edgeTargetNodeIndices,
    edgeColors,
    edgeWidths,
    labels,
    bounds: scene.bounds,
    spacing: scene.spacing,
    edgeStats: {
      total: scene.edgeStats.total,
      rendered: drawEdgeCount,
      hiddenByLod:
        scene.edgeStats.hiddenByLod +
        (scene.edgeStats.rendered - drawEdgeCount),
      hiddenByFilter: scene.edgeStats.hiddenByFilter,
    },
    nodeStats: {
      total: scene.nodeStats.total,
      visible: drawCount,
      hiddenByFilter: scene.nodeStats.hiddenByFilter,
    },
  };
}

/** Resolve pinned (never-culled) node ids to scene indices. */
export function pinnedIndicesForIds(
  scene: BinaryGpuScene,
  ids: ReadonlyArray<string | null | undefined>,
): Set<number> {
  const indices = new Set<number>();
  for (const id of ids) {
    if (!id) continue;
    const index = scene.getNodeIndexById(id);
    if (index !== undefined) indices.add(index);
  }
  return indices;
}
