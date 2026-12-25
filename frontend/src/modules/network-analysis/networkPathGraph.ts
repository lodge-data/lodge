import type { GraphEdge, GraphMeta, GraphNode, GraphResponse } from "./types";

export function graphEndpointId(endpoint: unknown): string {
  if (typeof endpoint === "object" && endpoint !== null && "id" in endpoint) {
    const id = (endpoint as { id?: unknown }).id;
    return id == null ? "" : String(id);
  }
  return endpoint == null ? "" : String(endpoint);
}

export function highlightedPathEdgeKeys(
  highlightedPath: readonly string[],
): Set<string> {
  const keys = new Set<string>();
  for (let index = 1; index < highlightedPath.length; index += 1) {
    const source = highlightedPath[index - 1];
    const target = highlightedPath[index];
    keys.add(pathEdgeKey(source, target));
    keys.add(pathEdgeKey(target, source));
  }
  return keys;
}

export function isHighlightedPathEdge(
  highlightedEdgeKeys: ReadonlySet<string>,
  edge: Pick<GraphEdge, "source" | "target">,
): boolean {
  return highlightedEdgeKeys.has(
    pathEdgeKey(graphEndpointId(edge.source), graphEndpointId(edge.target)),
  );
}

export function buildPathGraph(
  entityIds: readonly string[],
  nodes: readonly GraphNode[],
  edges: readonly GraphEdge[],
): GraphResponse | null {
  const nodeById = new Map(nodes.map((node) => [node.id, node]));
  const pathNodes = entityIds.map((id) => nodeById.get(id));
  if (pathNodes.some((node) => node === undefined)) return null;

  const pathEdgeKeys = highlightedPathEdgeKeys(entityIds);
  const pathEdges = edges.filter((edge) =>
    isHighlightedPathEdge(pathEdgeKeys, edge),
  );
  const coveredSteps = new Set(
    pathEdges.map((edge) =>
      pathEdgeKey(graphEndpointId(edge.source), graphEndpointId(edge.target)),
    ),
  );
  for (let index = 1; index < entityIds.length; index += 1) {
    const source = entityIds[index - 1];
    const target = entityIds[index];
    if (
      !coveredSteps.has(pathEdgeKey(source, target)) &&
      !coveredSteps.has(pathEdgeKey(target, source))
    ) {
      return null;
    }
  }

  return {
    nodes: pathNodes as GraphNode[],
    edges: pathEdges,
    meta: pathGraphMeta(pathNodes.length, pathEdges),
  };
}

export function pathGraphMeta(
  nodeCount: number,
  edges: readonly GraphEdge[],
): GraphMeta {
  const relationshipTypeCounts: Record<string, number> = {};
  for (const edge of edges) {
    relationshipTypeCounts[edge.relationship_type] =
      (relationshipTypeCounts[edge.relationship_type] ?? 0) + 1;
  }
  return {
    total_entities: nodeCount,
    total_relationships: edges.length,
    returned_nodes: nodeCount,
    returned_edges: edges.length,
    communities_detected: 0,
    type_counts: {},
    relationship_type_counts: relationshipTypeCounts,
  };
}

function pathEdgeKey(source: string, target: string): string {
  return `${source}\u0000${target}`;
}
