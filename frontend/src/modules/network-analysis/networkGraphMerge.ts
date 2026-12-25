import type {
  ColorMode,
  GraphEdge,
  GraphMeta,
  GraphNode,
  GraphResponse,
  SizeMetric,
} from "./types";

type CompactGraphNode = [
  string,
  string,
  string,
  number,
  number,
  number,
  number,
  number,
  number,
  number,
  number,
  number,
];

type CompactGraphEdge = [
  string,
  string,
  string,
  string,
  number,
  number,
  number,
  boolean,
  // Valid-time bounds as epoch seconds (null = unbounded); absent on
  // payloads from servers predating valid time.
  (number | null)?,
  (number | null)?,
];

export function expandGraphResponse(data: GraphResponse): GraphResponse {
  const rawNodes = data.nodes as unknown[];
  const rawEdges = data.edges as unknown[];
  if (rawNodes.length > 0 && Array.isArray(rawNodes[0])) {
    data = {
      ...data,
      nodes: (rawNodes as CompactGraphNode[]).map((node) => ({
        id: node[0],
        label: node[1],
        entity_type: node[2],
        mention_count: node[3],
        source_document_count: node[4],
        metrics: {
          degree: node[5],
          pagerank: node[6],
          betweenness: node[7],
          community: node[8],
        },
        x: node[9],
        y: node[10],
        lod_rank: node[11],
      })),
    };
  }
  if (rawEdges.length > 0 && Array.isArray(rawEdges[0])) {
    data = {
      ...data,
      edges: (rawEdges as CompactGraphEdge[]).map((edge) => ({
        id: edge[0],
        source: edge[1],
        target: edge[2],
        relationship_type: edge[3],
        lod_rank: edge[4],
        source_community: edge[5],
        target_community: edge[6],
        intra_community: edge[7],
        valid_from: edge[8] ?? null,
        valid_to: edge[9] ?? null,
      })),
    };
  }
  return data;
}

export function graphEdgeKey(edge: GraphEdge): string {
  return (
    edge.id ||
    `${edge.source}\u0000${edge.target}\u0000${edge.relationship_type}`
  );
}

export function mergeGraphNodes(
  previous: GraphNode[],
  incoming: GraphNode[],
  applyVisualProps: (
    nodes: GraphNode[],
    metric: SizeMetric,
    mode: ColorMode,
  ) => GraphNode[],
  sizeMetric: SizeMetric,
  colorMode: ColorMode,
): GraphNode[] {
  if (incoming.length === 0) return previous;
  const merged = new Map(previous.map((node) => [node.id, node]));
  let changed = false;
  for (const node of incoming) {
    const existing = merged.get(node.id);
    if (!existing) {
      merged.set(node.id, node);
      changed = true;
      continue;
    }
    merged.set(node.id, { ...existing, ...node });
    changed = true;
  }
  return changed
    ? applyVisualProps(Array.from(merged.values()), sizeMetric, colorMode)
    : previous;
}

export function mergeGraphEdges(
  previous: GraphEdge[],
  incoming: GraphEdge[],
): GraphEdge[] {
  if (incoming.length === 0) return previous;
  const merged = new Map(previous.map((edge) => [graphEdgeKey(edge), edge]));
  let changed = false;
  for (const edge of incoming) {
    const id =
      typeof edge.id === "string" && edge.id.length > 0
        ? edge.id
        : graphEdgeKey(edge);
    const normalized = { ...edge, id };
    const key = graphEdgeKey(normalized);
    const existing = merged.get(key);
    if (existing === normalized) continue;
    merged.set(key, existing ? { ...existing, ...normalized } : normalized);
    changed = true;
  }
  return changed ? Array.from(merged.values()) : previous;
}

export function mergeViewportMeta(
  previous: GraphMeta | null,
  next: GraphMeta,
  loadedNodes: number,
  loadedEdges: number,
): GraphMeta {
  if (!previous) {
    return {
      ...next,
      returned_nodes: loadedNodes,
      returned_edges: loadedEdges,
    };
  }
  const previousWindow = previous.graph_window;
  const nextWindow = next.graph_window;
  const graphWindow = previousWindow ?? nextWindow;
  return {
    ...previous,
    returned_nodes: loadedNodes,
    returned_edges: loadedEdges,
    type_counts: mergeCounts(previous.type_counts, next.type_counts),
    relationship_type_counts: mergeCounts(
      previous.relationship_type_counts,
      next.relationship_type_counts,
    ),
    graph_window: graphWindow
      ? {
          ...graphWindow,
          has_more_nodes:
            previousWindow?.has_more_nodes === true ||
            nextWindow?.has_more_nodes === true,
          has_more_edges:
            previousWindow?.has_more_edges === true ||
            nextWindow?.has_more_edges === true,
        }
      : undefined,
  };
}

export function mergeCounts(
  previous: Record<string, number> | undefined,
  next: Record<string, number>,
): Record<string, number> {
  if (!previous) return next;
  const merged = { ...previous };
  for (const [key, count] of Object.entries(next)) {
    merged[key] = Math.max(merged[key] ?? 0, count);
  }
  return merged;
}

export function mergeFilterMeta(
  previous: GraphMeta | null,
  next: GraphMeta,
): GraphMeta {
  return {
    ...next,
    type_counts: mergeCounts(previous?.type_counts, next.type_counts),
    relationship_type_counts: mergeCounts(
      previous?.relationship_type_counts,
      next.relationship_type_counts,
    ),
  };
}
