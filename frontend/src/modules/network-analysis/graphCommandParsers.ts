import { validateId } from "./paneHandle";
import type {
  GraphEdge,
  GraphNode,
  HighlightNodesCommand,
  HighlightPathCommand,
  IncludeSubgraphCommand,
} from "./types";

export function parseHighlightPath(
  value: unknown,
): HighlightPathCommand | null {
  if (!value || typeof value !== "object") return null;
  const candidate = value as Partial<HighlightPathCommand>;
  if (!Array.isArray(candidate.entity_ids)) return null;
  if (
    candidate.entity_ids.length < 2 ||
    candidate.entity_ids.some(
      (id) => typeof id !== "string" || validateId(id) === null,
    )
  ) {
    return null;
  }
  const entityIds = candidate.entity_ids as string[];
  if (new Set(entityIds).size !== entityIds.length) return null;
  const entityIdSet = new Set(entityIds);
  const nodes = Array.isArray(candidate.nodes)
    ? candidate.nodes
        .map(parseGraphNode)
        .filter(
          (node): node is GraphNode =>
            node !== null && entityIdSet.has(node.id),
        )
    : undefined;
  const edges = Array.isArray(candidate.edges)
    ? candidate.edges
        .map(parseGraphEdge)
        .filter(
          (edge): edge is GraphEdge =>
            edge !== null &&
            entityIdSet.has(edge.source) &&
            entityIdSet.has(edge.target),
        )
    : undefined;
  return {
    entity_ids: entityIds,
    nodes,
    edges,
    from_label:
      typeof candidate.from_label === "string"
        ? candidate.from_label
        : undefined,
    to_label:
      typeof candidate.to_label === "string" ? candidate.to_label : undefined,
  };
}

export function parseHighlightNodes(
  value: unknown,
): HighlightNodesCommand | null {
  if (!value || typeof value !== "object") return null;
  const candidate = value as Partial<HighlightNodesCommand>;
  if (!Array.isArray(candidate.entity_ids)) return null;
  const entityIds = candidate.entity_ids.filter(
    (id): id is string => typeof id === "string" && id.length > 0,
  );
  if (entityIds.length === 0) return null;
  return {
    entity_ids: entityIds,
    label: typeof candidate.label === "string" ? candidate.label : undefined,
  };
}

/**
 * A parsed node that may also carry a declared geographic position.
 *
 * ``GraphNode`` has no lon/lat of its own: in the relational space
 * those fields mean nothing, and folding them onto ``x``/``y`` would
 * pin an agent-supplied node to (lon, lat) in force-layout
 * coordinates — a spot near the origin that is not where the layout
 * would have put it. Kept as a separate, optional pair so a
 * geographic pane can place a node the agent injected via
 * ``include_subgraph`` / ``highlight_path`` while a relational pane
 * ignores it and lets the simulation do its job.
 */
export interface ParsedGraphNode extends GraphNode {
  lon?: number;
  lat?: number;
}

function parseGeoPosition(
  node: Record<string, unknown>,
): { lon: number; lat: number } | null {
  const lon = node.lon;
  const lat = node.lat;
  // Both or neither: half a coordinate cannot be drawn, and silently
  // defaulting the missing half would place the node in the ocean.
  if (typeof lon !== "number" || typeof lat !== "number") return null;
  if (!Number.isFinite(lon) || !Number.isFinite(lat)) return null;
  if (lon < -180 || lon > 180 || lat < -90 || lat > 90) return null;
  return { lon, lat };
}

export function parseGraphNode(value: unknown): ParsedGraphNode | null {
  if (!value || typeof value !== "object") return null;
  const node = value as Record<string, unknown>;
  const id = typeof node.id === "string" ? node.id : node.entity_id;
  const label =
    typeof node.label === "string"
      ? node.label
      : typeof node.canonical_name === "string"
        ? node.canonical_name
        : null;
  const entityType =
    typeof node.entity_type === "string"
      ? node.entity_type
      : typeof node.type === "string"
        ? node.type
        : null;
  if (typeof id !== "string" || !validateId(id) || !label || !entityType) {
    return null;
  }
  const metrics =
    node.metrics && typeof node.metrics === "object"
      ? (node.metrics as Partial<GraphNode["metrics"]>)
      : {};
  return {
    id,
    label,
    entity_type: entityType,
    mention_count:
      typeof node.mention_count === "number" ? node.mention_count : 1,
    source_document_count:
      typeof node.source_document_count === "number"
        ? node.source_document_count
        : 0,
    metrics: {
      degree: typeof metrics.degree === "number" ? metrics.degree : 0,
      pagerank: typeof metrics.pagerank === "number" ? metrics.pagerank : 0,
      betweenness:
        typeof metrics.betweenness === "number" ? metrics.betweenness : 0,
      community: typeof metrics.community === "number" ? metrics.community : 0,
    },
    x: typeof node.x === "number" ? node.x : undefined,
    y: typeof node.y === "number" ? node.y : undefined,
    lod_rank: typeof node.lod_rank === "number" ? node.lod_rank : undefined,
    ...(parseGeoPosition(node) ?? {}),
  };
}

export function parseGraphEdge(value: unknown): GraphEdge | null {
  if (!value || typeof value !== "object") return null;
  const edge = value as Record<string, unknown>;
  const source =
    typeof edge.source === "string" ? edge.source : edge.from_entity_id;
  const target =
    typeof edge.target === "string" ? edge.target : edge.to_entity_id;
  const relationshipType =
    typeof edge.relationship_type === "string"
      ? edge.relationship_type
      : typeof edge.edge_type === "string"
        ? edge.edge_type
        : "related_to";
  if (
    typeof source !== "string" ||
    typeof target !== "string" ||
    !validateId(source) ||
    !validateId(target)
  ) {
    return null;
  }
  return {
    id:
      typeof edge.id === "string" && edge.id.length > 0
        ? edge.id
        : `${source}:${relationshipType}:${target}`,
    source,
    target,
    relationship_type: relationshipType,
    lod_rank: typeof edge.lod_rank === "number" ? edge.lod_rank : undefined,
  };
}

export function parseIncludeSubgraph(
  value: unknown,
): IncludeSubgraphCommand | null {
  if (!value || typeof value !== "object") return null;
  const candidate = value as Record<string, unknown>;
  const nodes = Array.isArray(candidate.nodes)
    ? candidate.nodes
        .map(parseGraphNode)
        .filter((node): node is GraphNode => node !== null)
    : [];
  if (nodes.length === 0) return null;
  const nodeIds = new Set(nodes.map((node) => node.id));
  const edges = Array.isArray(candidate.edges)
    ? candidate.edges
        .map(parseGraphEdge)
        .filter(
          (edge): edge is GraphEdge =>
            edge !== null &&
            nodeIds.has(edge.source) &&
            nodeIds.has(edge.target),
        )
    : [];
  const highlightEntityIds = Array.isArray(candidate.highlight_entity_ids)
    ? candidate.highlight_entity_ids.filter(
        (id): id is string => typeof id === "string" && validateId(id) !== null,
      )
    : undefined;
  return {
    nodes,
    edges,
    highlight_entity_ids: highlightEntityIds,
    label: typeof candidate.label === "string" ? candidate.label : undefined,
  };
}
