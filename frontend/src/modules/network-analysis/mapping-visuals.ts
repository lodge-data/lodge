/**
 * Visual-binding helpers for mapping-sourced networks.
 *
 * When a NetworkMapping declares ``color_by_col`` / ``size_by_col``
 * bindings the frontend assigns colors + sizes from the node's raw
 * attributes instead of the entity-pipeline metrics (PageRank, type
 * counts, etc.). The mapping path never computes real graph metrics
 * on the client, so these helpers keep the logic self-contained.
 *
 * shape_by_col is explicitly deferred. react-force-graph-2d draws
 * circles by default; swapping to arbitrary shapes would require a
 * custom `nodeCanvasObject` renderer that is out of scope for v1.
 */

import type { GraphEdge, GraphNode } from "./types";

/**
 * Categorical palette — shared with useNetworkData so entity and
 * mapping workspaces look visually consistent.
 */
export const CATEGORICAL_PALETTE: readonly string[] = [
  "#6366f1",
  "#f59e0b",
  "#10b981",
  "#ef4444",
  "#8b5cf6",
  "#ec4899",
  "#14b8a6",
  "#f97316",
  "#3b82f6",
  "#84cc16",
  "#06b6d4",
  "#e11d48",
  "#a855f7",
  "#22c55e",
  "#eab308",
];

/** Stable string hash (djb2) — used for hash-based color bucketing. */
function djb2(input: string): number {
  let hash = 5381;
  for (let i = 0; i < input.length; i++) {
    hash = ((hash << 5) + hash + input.charCodeAt(i)) | 0;
  }
  return hash >>> 0;
}

/**
 * Map an arbitrary attribute value to a palette color. ``null`` /
 * ``undefined`` values collapse to a neutral gray so missing data is
 * visually distinguishable.
 */
export function hashToColor(value: unknown): string {
  if (value === null || value === undefined || value === "") {
    return "#6b7280";
  }
  const key = String(value);
  const idx = djb2(key) % CATEGORICAL_PALETTE.length;
  return CATEGORICAL_PALETTE[idx];
}

const MIN_SIZE = 4;
const MAX_SIZE = 32;

/**
 * Linear scale helper. When ``max === min`` every node gets the same
 * mid-range size, which looks better than collapsing to MIN_SIZE.
 */
function linearSize(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return (MIN_SIZE + MAX_SIZE) / 2;
  if (max <= min) return (MIN_SIZE + MAX_SIZE) / 2;
  const t = (value - min) / (max - min);
  return MIN_SIZE + t * (MAX_SIZE - MIN_SIZE);
}

/**
 * Convert a mapping graph response into ``GraphNode[]``/``GraphEdge[]``
 * shaped rows so downstream components (NetworkCanvas, stats, detail
 * panels) can consume them without branching.
 *
 * Bindings:
 * - ``color_by_col``: bucket distinct attribute values via
 *   ``hashToColor``. Absent → neutral gray.
 * - ``size_by_col``: linear scale min→max across [MIN_SIZE, MAX_SIZE]
 *   if the column is numeric (``sizedByColumn``). Otherwise ``val`` is left
 *   unset: the caller sizes the nodes for the pane's size mode with
 *   ``withNodeSizes`` (uniform by default, connections from
 *   ``metrics.degree``), so a size toggle never re-styles the graph.
 * - ``shape_by_col``: deferred (see module docstring).
 */
export function styleMappingNodes(
  rawNodes: Array<{
    id: string | number;
    label?: unknown;
    [k: string]: unknown;
  }>,
  rawEdges: Array<{ source: string | number; target: string | number }>,
  bindings: {
    color_by_col: string | null;
    size_by_col: string | null;
  },
): { nodes: GraphNode[]; edges: GraphEdge[]; sizedByColumn: boolean } {
  const { color_by_col, size_by_col } = bindings;

  // Degree map — surfaced as metrics.degree, which "Size by connections"
  // and the detail panel read.
  const degree = new Map<string, number>();
  for (const e of rawEdges) {
    const s = String(e.source);
    const t = String(e.target);
    degree.set(s, (degree.get(s) ?? 0) + 1);
    degree.set(t, (degree.get(t) ?? 0) + 1);
  }

  // Size scale — computed once over the numeric column (if any) so
  // every node shares the same min/max.
  let sizeRange: { min: number; max: number } | null = null;
  let sizeColIsNumeric = false;
  if (size_by_col) {
    const numeric: number[] = [];
    for (const n of rawNodes) {
      const raw = n[size_by_col];
      if (typeof raw === "number" && Number.isFinite(raw)) {
        numeric.push(raw);
      }
    }
    if (numeric.length > 0) {
      sizeColIsNumeric = true;
      let min = Number.POSITIVE_INFINITY;
      let max = Number.NEGATIVE_INFINITY;
      for (const value of numeric) {
        if (value < min) min = value;
        if (value > max) max = value;
      }
      sizeRange = {
        min,
        max,
      };
    }
  }

  const styled: GraphNode[] = rawNodes.map((n) => {
    const id = String(n.id);
    const label =
      n.label === null || n.label === undefined ? id : String(n.label);

    const color = color_by_col ? hashToColor(n[color_by_col]) : "#6366f1";

    let val: number | undefined;
    if (size_by_col && sizeColIsNumeric && sizeRange) {
      const raw = n[size_by_col];
      val =
        typeof raw === "number" && Number.isFinite(raw)
          ? linearSize(raw, sizeRange.min, sizeRange.max)
          : (MIN_SIZE + MAX_SIZE) / 2;
    }

    // Fit the (mostly unused on the mapping path) GraphNode interface.
    // Keep raw attributes accessible under `properties` so the detail
    // panel / filter catalog can show them unchanged.
    return {
      id,
      label,
      entity_type: color_by_col ? String(n[color_by_col] ?? "") : "node",
      properties: { ...n },
      mention_count: 0,
      source_document_count: 0,
      metrics: {
        degree: degree.get(id) ?? 0,
        pagerank: 0,
        betweenness: 0,
        community: 0,
      },
      color,
      val,
    };
  });

  const edges: GraphEdge[] = rawEdges.map((e, idx) => ({
    id: `e${idx}`,
    source: String(e.source),
    target: String(e.target),
    relationship_type: "edge",
  }));

  return {
    nodes: styled,
    edges,
    sizedByColumn: Boolean(size_by_col && sizeColIsNumeric),
  };
}

/**
 * Apply colour to entity-shaped nodes (the shape produced by
 * ``serialise_entity_graph`` server-side and consumed by ``useNetworkData``
 * live as well as by entity-graph publications). Size is applied separately
 * with ``withNodeSizes`` so a size toggle never re-colours the graph.
 *
 * Pure function: callers pass their own palette maps so colors stay
 * stable across calls when reused (the live entity hook keeps refs;
 * a one-shot publication viewer can pass fresh empty maps each time).
 */
export function styleEntityNodes(
  rawNodes: GraphNode[],
  options: {
    colorMode?: "entity_type" | "community";
    typeColors?: Map<string, string>;
    communityColors?: Map<number, string>;
  } = {},
): GraphNode[] {
  const colorMode = options.colorMode ?? "entity_type";
  const typeColors = options.typeColors ?? new Map<string, string>();
  const communityColors = options.communityColors ?? new Map<number, string>();

  const colorFromMap = <K>(key: K, palette: Map<K, string>): string => {
    const cached = palette.get(key);
    if (cached) return cached;
    const next = CATEGORICAL_PALETTE[palette.size % CATEGORICAL_PALETTE.length];
    palette.set(key, next);
    return next;
  };

  return rawNodes.map((n) => {
    const color =
      colorMode === "entity_type"
        ? colorFromMap(n.entity_type, typeColors)
        : colorFromMap(n.metrics.community, communityColors);
    return { ...n, color };
  });
}
