import type { EntityDetail, GraphEdge, GraphNode } from "./types";

export function hydrateGraphNodeEntityDetail(
  detail: EntityDetail,
  graphPreview: EntityDetail | null,
): EntityDetail {
  if (!graphPreview) {
    return { ...detail, detail_status: "hydrated" };
  }

  return {
    ...detail,
    detail_status: "hydrated",
    // These values describe the graph snapshot currently on screen. Entity
    // profile hydration may observe a newer projection state, so replacing
    // them makes the counters flash and then reset to sparse row defaults.
    mention_count: graphPreview.mention_count,
    source_documents: graphPreview.source_documents,
    metrics: {
      ...detail.metrics,
      ...graphPreview.metrics,
    },
  };
}

/**
 * The fast summary read (no relationship window, no degree) laid over the
 * graph's preview. The panel can show every field from this while the full
 * read is still out; it keeps the preview's relationships, which are the
 * edges already on screen, and is marked ``summary`` so the links section
 * knows more may arrive.
 */
export function summarizeGraphNodeEntityDetail(
  summary: EntityDetail,
  graphPreview: EntityDetail | null,
): EntityDetail {
  const hydrated = hydrateGraphNodeEntityDetail(summary, graphPreview);
  return {
    ...hydrated,
    detail_status: "summary",
    relationships: graphPreview?.relationships ?? [],
    relationships_window: undefined,
  };
}

export function buildGraphNodeEntityDetail(
  selectedId: string,
  allNodes: GraphNode[],
  allEdges: GraphEdge[],
): EntityDetail | null {
  const node = allNodes.find((candidate) => candidate.id === selectedId);
  if (!node) return null;

  const nodeById = new Map<string, GraphNode>();
  for (const candidate of allNodes) {
    nodeById.set(candidate.id, candidate);
  }

  const relationships: EntityDetail["relationships"] = [];
  for (const edge of allEdges) {
    const sourceId = String(edge.source);
    const targetId = String(edge.target);
    if (sourceId === selectedId) {
      const other = nodeById.get(targetId);
      if (other) {
        relationships.push(buildRelationship(edge, "outgoing", other));
      }
    } else if (targetId === selectedId) {
      const other = nodeById.get(sourceId);
      if (other) {
        relationships.push(buildRelationship(edge, "incoming", other));
      }
    }
  }

  return {
    id: node.id,
    entity_type: node.entity_type,
    canonical_name: node.label,
    aliases: [node.label],
    properties: node.properties ?? {},
    mention_count: node.mention_count,
    source_documents: Array.from(
      { length: node.source_document_count ?? 0 },
      (_, index) => String(index),
    ),
    context_summary: "",
    metrics: node.metrics,
    relationships,
  };
}

function buildRelationship(
  edge: GraphEdge,
  direction: "incoming" | "outgoing",
  other: GraphNode,
): EntityDetail["relationships"][number] {
  return {
    id: edge.id,
    direction,
    relationship_type: edge.relationship_type,
    entity_id: other.id,
    entity_name: other.label,
    entity_type: other.entity_type,
    review_status: edge.review_status ?? undefined,
    confidence: edge.confidence,
    source_kind: edge.source_kind,
    evidence_count: edge.evidence_count,
    freshness: edge.freshness,
    source: edge.relationship_source,
    lineage: edge.lineage,
    locators: edge.locators,
    evidence: edge.evidence,
    review: edge.review,
    valid_from: edge.valid_from,
    valid_to: edge.valid_to,
  };
}
