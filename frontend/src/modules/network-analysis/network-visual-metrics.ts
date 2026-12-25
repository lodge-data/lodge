import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import type { GraphNode, SizeMetric } from "./types";

const MIN_NODE_VISUAL_VALUE = 2;
const NODE_VISUAL_VALUE_RANGE = 20;

/** Where every node sits on the metric scale when sizing is ``uniform``.
 *  One constant for every renderer, so a uniform relational graph, map, and
 *  WebGL-off fallback draw nodes at the same relative size. A fifth of the
 *  range keeps a dense uniform graph readable rather than a wall of discs. */
export const UNIFORM_NODE_METRIC_FRACTION = 0.2;

export function scaledNodeVisualValue(value: number, maxValue: number): number {
  const finiteValue =
    typeof value === "number" && Number.isFinite(value) ? value : 0;
  const finiteMax =
    typeof maxValue === "number" && Number.isFinite(maxValue) && maxValue > 0
      ? maxValue
      : 1;
  return (
    MIN_NODE_VISUAL_VALUE +
    (Math.max(0, finiteValue) / finiteMax) * NODE_VISUAL_VALUE_RANGE
  );
}

export function gpuNodeRadius(value: number, maxValue: number): number {
  return Math.sqrt(scaledNodeVisualValue(value, maxValue)) * 2;
}

export function nodeVisualMetricValue(
  node: GraphNode,
  metric: SizeMetric,
): number {
  if (metric === "uniform") return UNIFORM_NODE_METRIC_FRACTION;
  const value =
    metric === "mention_count"
      ? node.mention_count
      : (node.metrics[metric] ?? 0);
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

export function maxNodeVisualMetricValue(
  nodes: readonly GraphNode[],
  metric: SizeMetric,
): number {
  if (metric === "uniform") return 1;
  let maxValue = 1;
  for (const node of nodes) {
    const value = nodeVisualMetricValue(node, metric);
    if (value > maxValue) maxValue = value;
  }
  return maxValue;
}

/**
 * Per-node size input for a packed artifact, ready for ``gpuNodeRadius`` /
 * ``scaledNodeVisualValue``: read ``values[index]`` against ``max``, or, when
 * ``values`` is null (``uniform``), give every node ``uniformValue`` and
 * compute that one radius outside the per-node loop.
 *
 * A metric prefers the server's ``metricMax`` and scans the array only when it
 * is missing, so the common case stays O(1) before the per-node loop. ``max``
 * is always finite and positive.
 */
export interface PackedNodeSizeSource {
  values: ArrayLike<number> | null;
  uniformValue: number;
  max: number;
}

export function packedNodeSizeSource(
  graph: Pick<PackedNetworkBinaryGraph, "arrays" | "metricMax" | "nodeCount">,
  metric: SizeMetric,
): PackedNodeSizeSource {
  if (metric === "uniform") {
    return { values: null, uniformValue: UNIFORM_NODE_METRIC_FRACTION, max: 1 };
  }
  const arrays = graph.arrays;
  const values =
    metric === "degree"
      ? arrays.nodeDegree
      : metric === "betweenness"
        ? arrays.nodeBetweenness
        : metric === "mention_count"
          ? arrays.nodeMentionCount
          : arrays.nodePagerank;
  let max = graph.metricMax?.[metric] ?? 0;
  if (!Number.isFinite(max) || max <= 0) {
    max = 0;
    for (let index = 0; index < graph.nodeCount; index += 1) {
      max = Math.max(max, values[index] ?? 0);
    }
  }
  // An empty or all-zero metric still divides safely.
  return {
    values,
    uniformValue: 0,
    max: Number.isFinite(max) && max > 0 ? max : 1,
  };
}

/**
 * The same nodes with ``val`` set for ``metric`` on the shared 2..22 scale
 * (painted as ``sqrt(val) * 2``). Kept apart from colouring and layout so a
 * size change re-scales only ``val`` instead of re-styling every node.
 */
export function withNodeSizes(
  nodes: readonly GraphNode[],
  metric: SizeMetric,
): GraphNode[] {
  const max = maxNodeVisualMetricValue(nodes, metric);
  return nodes.map((node) => ({
    ...node,
    val: scaledNodeVisualValue(nodeVisualMetricValue(node, metric), max),
  }));
}
