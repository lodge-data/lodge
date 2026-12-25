import type {
  GraphEdge,
  GraphNode,
  GraphResponse,
  MappingGraphResponse,
} from "@/modules/network-analysis/types";

export function mappingGraphPreview(
  graph: MappingGraphResponse,
  locator: Record<string, unknown> | null,
): { nodes: GraphNode[]; edges: GraphEdge[]; selectedNodeId: string | null } {
  const nodes = graph.nodes.slice(0, 120).map((node, index): GraphNode => {
    const id = String(node.id);
    return {
      id,
      label: String(node.label ?? node.id),
      entity_type: "record",
      properties: node,
      mention_count: 1,
      source_document_count: 0,
      metrics: {
        degree: 1,
        pagerank: 0,
        betweenness: 0,
        community: index % 8,
      },
      val: 5,
      color: "#2563eb",
    };
  });
  const visibleIds = new Set(nodes.map((node) => node.id));
  const edges = graph.edges
    .filter((edge) => visibleIds.has(String(edge.source)) && visibleIds.has(String(edge.target)))
    .slice(0, 240)
    .map((edge, index): GraphEdge => ({
      id: `mapping-edge-${index}`,
      source: String(edge.source),
      target: String(edge.target),
      relationship_type: "linked",
      confidence: null,
    }));
  return {
    nodes,
    edges,
    selectedNodeId: selectedNetworkNodeId(locator, visibleIds),
  };
}

export function entityGraphPreview(
  graph: GraphResponse,
  locator: Record<string, unknown> | null,
): { nodes: GraphNode[]; edges: GraphEdge[]; selectedNodeId: string | null } {
  const nodes = graph.nodes.slice(0, 120);
  const visibleIds = new Set(nodes.map((node) => node.id));
  const edges = graph.edges
    .filter((edge) => visibleIds.has(String(edge.source)) && visibleIds.has(String(edge.target)))
    .slice(0, 240);
  return {
    nodes,
    edges,
    selectedNodeId: selectedNetworkNodeId(locator, visibleIds),
  };
}

export function graphPreviewFromPublicationPayload(
  payload: unknown,
  locator: Record<string, unknown> | null,
): { nodes: GraphNode[]; edges: GraphEdge[]; selectedNodeId: string | null } | null {
  if (!payload || typeof payload !== "object") return null;
  const maybe = payload as {
    nodes?: unknown;
    edges?: unknown;
    mapping?: unknown;
    payload?: { nodes?: unknown; edges?: unknown };
  };
  const directNodes = Array.isArray(maybe.nodes) ? maybe.nodes : null;
  const directEdges = Array.isArray(maybe.edges) ? maybe.edges : null;
  if (directNodes && directEdges) {
    return mappingGraphPreview(
      {
        nodes: directNodes as MappingGraphResponse["nodes"],
        edges: directEdges as MappingGraphResponse["edges"],
        stats: {
          node_count: directNodes.length,
          edge_count: directEdges.length,
          truncated: false,
          row_cap: directNodes.length,
        },
      },
      locator,
    );
  }
  const nestedNodes = Array.isArray(maybe.payload?.nodes) ? maybe.payload.nodes : null;
  const nestedEdges = Array.isArray(maybe.payload?.edges) ? maybe.payload.edges : null;
  if (!nestedNodes || !nestedEdges) return null;
  return mappingGraphPreview(
    {
      nodes: nestedNodes as MappingGraphResponse["nodes"],
      edges: nestedEdges as MappingGraphResponse["edges"],
      stats: {
        node_count: nestedNodes.length,
        edge_count: nestedEdges.length,
        truncated: false,
        row_cap: nestedNodes.length,
      },
    },
    locator,
  );
}

function selectedNetworkNodeId(
  locator: Record<string, unknown> | null,
  visibleIds: Set<string>,
): string | null {
  const candidates = [
    locator?.node_id,
    locator?.entity_id,
    locator?.source,
    locator?.target,
  ];
  for (const candidate of candidates) {
    if (typeof candidate === "string" && visibleIds.has(candidate)) return candidate;
    if (typeof candidate === "number" && visibleIds.has(String(candidate))) {
      return String(candidate);
    }
  }
  return null;
}
