import { ApiRequestError } from "@/api/client";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import type { EntityDetail, GraphMeta, GraphProjectionStatus } from "./types";

const NETWORK_PROJECTION_PREPARING_MESSAGES = new Set([
  "network binary graph projection is being prepared",
  "network binary graph window is being prepared",
]);
const NETWORK_PROJECTION_STATUS_HEADER =
  "X-Lodge-Network-Graph-Projection-Status";
const NETWORK_PROJECTION_CURRENT_SIGNATURE_HEADER =
  "X-Lodge-Network-Graph-Current-Signature";

function isGraphProjectionStatus(
  value: string | null,
): value is GraphProjectionStatus {
  return (
    value === "fresh" ||
    value === "missing" ||
    value === "stale" ||
    value === "filtered"
  );
}

export function applyBinaryProjectionHeaders(
  data: PackedNetworkBinaryGraph,
  headers: Headers,
): PackedNetworkBinaryGraph {
  const status = headers.get(NETWORK_PROJECTION_STATUS_HEADER);
  if (!isGraphProjectionStatus(status) || status === "fresh") return data;
  const currentSignature = headers.get(
    NETWORK_PROJECTION_CURRENT_SIGNATURE_HEADER,
  );
  return {
    ...data,
    meta: {
      ...data.meta,
      graph_projection: {
        ...data.meta.graph_projection,
        status,
        current_signature:
          currentSignature ?? data.meta.graph_projection?.current_signature,
        can_recompute: true,
      },
    },
  };
}

export function projectionRetryDelayMs(attempt: number): number {
  return Math.min(3_000, Math.round(1_000 * 1.6 ** attempt));
}

export function preparingProjectionMeta(err: unknown): GraphMeta | null {
  if (
    !(err instanceof ApiRequestError) ||
    (err.status !== 202 && err.status !== 409)
  ) {
    return null;
  }
  const detail = err.rawDetail;
  if (!detail || typeof detail !== "object") return null;
  const message =
    "message" in detail && typeof detail.message === "string"
      ? detail.message
      : null;
  if (!message || !NETWORK_PROJECTION_PREPARING_MESSAGES.has(message)) {
    return null;
  }
  const graphProjection =
    "graph_projection" in detail && detail.graph_projection
      ? detail.graph_projection
      : null;
  if (!graphProjection || typeof graphProjection !== "object") return null;
  const projection = graphProjection as GraphMeta["graph_projection"];
  // Zero, not the projection's totals. This only runs while a projection is being
  // prepared, so there is no gated count to show yet -- and the raw figures the
  // meta used to carry were exactly the ones a caller could difference against
  // the gated totals once they arrived. "Preparing" already renders 0 returned
  // nodes and edges, so this is consistent rather than a new blank.
  return {
    total_entities: 0,
    total_relationships: 0,
    returned_nodes: 0,
    returned_edges: 0,
    communities_detected: 0,
    type_counts: {},
    relationship_type_counts: {},
    graph_projection: projection,
  };
}

export function buildBinaryNodeEntityPreview(
  graph: PackedNetworkBinaryGraph | null,
  nodeId: string,
): EntityDetail | null {
  const index = graph?.nodeIndexOf(nodeId);
  if (!graph || index === undefined) return null;
  const sourceDocumentCount = graph.arrays.nodeSourceDocumentCount[index] ?? 0;
  const label = graph.nodeLabelAt(index);
  return {
    id: nodeId,
    detail_status: "preview",
    entity_type: graph.entityTypeAt(index),
    canonical_name: label === nodeId ? "Loading details" : label,
    aliases: [],
    properties: {},
    mention_count: graph.arrays.nodeMentionCount[index] ?? 0,
    source_documents: Array.from({ length: sourceDocumentCount }, (_, i) =>
      String(i),
    ),
    context_summary: "",
    metrics: {
      degree: graph.arrays.nodeDegree[index] ?? 0,
      pagerank: graph.arrays.nodePagerank[index] ?? 0,
      betweenness: graph.arrays.nodeBetweenness[index] ?? 0,
      community: graph.arrays.nodeCommunity[index] ?? -1,
      lod_rank: graph.arrays.nodeLodRank[index] ?? index,
    },
    relationships_window: {
      limit: 0,
      returned: 0,
      has_more: false,
    },
    relationships: [],
  };
}
