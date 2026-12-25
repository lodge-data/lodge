import type { SizeMetric } from "./types";

/**
 * What a network pane sizes its nodes by, as commands, saved pane state, app
 * embeds (``nodeSize``), and agents spell it.
 *
 * ``uniform`` (the default) draws every node at one size. ``connections``
 * sizes a node by how many relationships it has. The remaining values size by
 * the packed graph metric of the same name. Internally ``connections`` is the
 * ``degree`` metric; this module is the only place the two spellings meet.
 */
export const NODE_SIZE_VALUES = [
  "uniform",
  "connections",
  "pagerank",
  "betweenness",
  "mention_count",
] as const;

export type NodeSize = (typeof NODE_SIZE_VALUES)[number];

/** Every internal size metric, which is also the legacy ``size_metric``
 *  command vocabulary (``degree`` is its spelling of ``connections``). */
const SIZE_METRICS: readonly SizeMetric[] = [
  "uniform",
  "degree",
  "pagerank",
  "betweenness",
  "mention_count",
];

export function isNodeSize(value: unknown): value is NodeSize {
  return (
    typeof value === "string" &&
    (NODE_SIZE_VALUES as readonly string[]).includes(value)
  );
}

function isSizeMetric(value: unknown): value is SizeMetric {
  return (
    typeof value === "string" &&
    (SIZE_METRICS as readonly string[]).includes(value)
  );
}

export function sizeMetricFromNodeSize(value: NodeSize): SizeMetric {
  return value === "connections" ? "degree" : value;
}

export function nodeSizeFromSizeMetric(metric: SizeMetric): NodeSize {
  return metric === "degree" ? "connections" : metric;
}

/**
 * The size a command asks for: ``"invalid"`` when it names ``node_size`` with
 * a value outside the vocabulary (the pane must refuse the whole command), the
 * metric when ``node_size`` or the legacy ``size_metric`` names one, and null
 * when the command says nothing about size. ``size_metric`` is still honoured
 * so apps and agents that send it keep working.
 */
export function sizeMetricFromCommand(
  cmd: Record<string, unknown>,
): SizeMetric | null | "invalid" {
  if ("node_size" in cmd) {
    return isNodeSize(cmd.node_size)
      ? sizeMetricFromNodeSize(cmd.node_size)
      : "invalid";
  }
  return isSizeMetric(cmd.size_metric) ? cmd.size_metric : null;
}

/**
 * The size a pane restores from saved state.
 *
 * ``node_size`` wins. Panes saved before it existed carry only the legacy
 * ``size_metric``, which every pane wrote unconditionally with its old
 * ``pagerank`` default. A legacy ``pagerank`` therefore cannot be told apart
 * from "never chose" and restores as ``uniform`` (null here). Any other legacy
 * value was an explicit choice and is honoured. The backend's
 * ``query_network_workspace`` applies the same rule.
 */
export function restoredSizeMetric(
  state: Record<string, unknown> | null | undefined,
): SizeMetric | null {
  if (!state) return null;
  if (isNodeSize(state.node_size)) {
    return sizeMetricFromNodeSize(state.node_size);
  }
  const legacy = state.size_metric;
  if (!isSizeMetric(legacy) || legacy === "pagerank") return null;
  return legacy;
}

/** Command-field form of ``restoredSizeMetric`` for snapshot replay. */
export function restoredNodeSizeCommand(
  state: Record<string, unknown>,
): NodeSize | null {
  const metric = restoredSizeMetric(state);
  if (metric !== null) return nodeSizeFromSizeMetric(metric);
  // A saved state that names neither field says nothing; one that carries the
  // ambiguous legacy default restores the new default explicitly so a live
  // pane replaying it does not keep a stale metric.
  return "size_metric" in state ? "uniform" : null;
}
