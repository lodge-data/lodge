import type {
  OntologyRelationshipEvidenceItem,
  OntologyRelationshipFreshness,
  OntologyRelationshipLineage,
  OntologyRelationshipLocators,
  OntologyRelationshipReview,
  OntologyRelationshipSource,
} from "./entity-types";

export interface GraphNode {
  id: string;
  label: string;
  entity_type: string;
  // Omitted by the live /network/graph window (detail is fetched separately
  // via /network/entity/{id}); present in publication-snapshot payloads.
  properties?: Record<string, unknown>;
  mention_count: number;
  source_document_count: number;
  /** Valid time in epoch seconds; null = unbounded on that side. Absent on a
   *  payload built before entities carried a window. */
  valid_from?: number | null;
  valid_to?: number | null;
  metrics: {
    degree: number;
    pagerank: number;
    betweenness: number;
    community: number;
  };
  // Rendering state (managed by force-graph)
  x?: number;
  y?: number;
  // d3-force pinning channels: when set, the simulation forces the
  // node to these coordinates instead of integrating velocity. Used
  // to keep user-dragged nodes anchored where they were dropped.
  fx?: number;
  fy?: number;
  lod_rank?: number;
  color?: string;
  val?: number;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  source_index?: number;
  target_index?: number;
  relationship_type: string;
  confidence?: number | null;
  review_status?: string | null;
  source_kind?: string | null;
  evidence_count?: number;
  freshness?: OntologyRelationshipFreshness;
  relationship_source?: OntologyRelationshipSource;
  lineage?: OntologyRelationshipLineage;
  locators?: OntologyRelationshipLocators;
  evidence?: OntologyRelationshipEvidenceItem[];
  review?: OntologyRelationshipReview;
  lod_rank?: number;
  source_community?: number;
  target_community?: number;
  intra_community?: boolean;
  /** Valid-time bounds as epoch seconds; null/absent = unbounded (timeless). */
  valid_from?: number | null;
  valid_to?: number | null;
}

export interface NetworkCanvasGroupAction {
  id: number;
  type: "pin" | "reset_positions" | "restore_positions";
  nodeIds: string[];
  positions?: Array<{ nodeId: string; position: [number, number] }>;
}

export type GraphProjectionStatus = "fresh" | "missing" | "stale" | "filtered";

export type GraphProjectionExecutionStatus =
  "queued" | "running" | "succeeded" | "dead_letter" | "cancelled";

export interface GraphProjectionExecutionMeta {
  id: string;
  asset_key: string;
  partition_key: string | null;
  status: GraphProjectionExecutionStatus;
  attempts: number;
  max_attempts: number;
  source: string;
  last_error?: string | null;
  last_started_at?: string | null;
  last_finished_at?: string | null;
  next_attempt_at: string;
  dead_lettered_at?: string | null;
  updated_at: string;
}

/**
 * The durable build the server queued for a viewport it had not packed yet.
 * Carried on a 202 so the pane can say whether that build is waiting,
 * running, or failed, instead of reporting an empty project.
 */
export interface GraphArtifactRequestMeta {
  id: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  last_error?: string | null;
}

export interface GraphProjectionMeta {
  status: GraphProjectionStatus;
  id?: string;
  signature?: string;
  current_signature?: string;
  layout_algorithm?: string;
  // Only the BINARY graph header populates these. The JSON `graph_projection`
  // meta deliberately stopped carrying them: it travels beside payload totals
  // that are gated per caller, and the projection row's raw figures differenced
  // against those disclose how much is hidden. They stay optional because
  // `network-binary-format.ts` still rebuilds meta from the packed header, which
  // carries its own counts -- the same leak by a different route, and its own
  // change because it means versioning that format.
  node_count?: number;
  edge_count?: number;
  community_count?: number;
  updated_at?: string;
  can_recompute?: boolean;
  execution?: GraphProjectionExecutionMeta | null;
  artifact_request?: GraphArtifactRequestMeta | null;
}

export type GraphWindowMode = "ranked" | "focus";

export interface GraphWindowMeta {
  mode: GraphWindowMode;
  max_nodes: number | null;
  max_edges: number;
  has_more_nodes: boolean;
  has_more_edges: boolean;
  center_entity_ids?: string[];
  /** Legacy singular spelling; first element of center_entity_ids. */
  center_entity_id?: string;
  hops?: number;
  center_missing?: boolean;
}

export interface GraphMeta {
  total_entities: number;
  total_relationships: number;
  returned_nodes: number;
  returned_edges: number;
  communities_detected: number;
  type_counts_page?: { offset: number; limit: number; total: number; has_more: boolean; next_offset: number | null; complete: boolean };
  relationship_type_counts_page?: { offset: number; limit: number; total: number; has_more: boolean; next_offset: number | null; complete: boolean };
  type_counts: Record<string, number>;
  relationship_type_counts: Record<string, number>;
  graph_projection?: GraphProjectionMeta;
  graph_window?: GraphWindowMeta;
}

export interface GraphResponse {
  nodes: GraphNode[];
  edges: GraphEdge[];
  meta: GraphMeta;
}

export interface GraphProjectionRecomputeResponse {
  graph_projection: GraphProjectionMeta;
}

/**
 * Response from ``/network/shortest-path``. ``path`` is the ordered list of
 * entity ids. ``length`` is ``-1`` when the two entities are not connected.
 * The API also returns a path subgraph for clients that need an isolated path
 * view; the network workbench treats paths as highlights on the existing graph.
 */
export interface ShortestPathResponse {
  path: string[];
  length: number;
  from: GraphNode;
  to: GraphNode;
  graph: GraphResponse;
}

/** Active shortest-path overlay state surfaced by the data hook. */
export interface PathInfo {
  fromLabel: string;
  toLabel: string;
  length: number;
}

export interface HighlightPathCommand {
  entity_ids: string[];
  nodes?: GraphNode[];
  edges?: GraphEdge[];
  from_label?: string;
  to_label?: string;
}

export interface HighlightNodesCommand {
  entity_ids: string[];
  label?: string;
}

export interface IncludeSubgraphCommand {
  nodes: GraphNode[];
  edges?: GraphEdge[];
  highlight_entity_ids?: string[];
  label?: string;
}

export interface GraphStats {
  node_count: number;
  edge_count: number;
  density: number;
  avg_degree: number;
  avg_clustering: number;
  components: number;
  largest_component_size: number;
  communities: { id: number; size: number }[];
  type_counts: Record<string, number>;
  relationship_type_counts: Record<string, number>;
}

/**
 * True when a valid-time window excludes the as-of instant.
 * Unbounded sides (null/undefined/NaN) never exclude: NaN comparisons are
 * false and NaN != null is true, so this one predicate serves both the
 * object shape (null bounds) and the packed Float64Array shape (NaN bounds).
 * Every render path dims through this helper so they cannot drift, and an
 * entity's own window is asked the same question as a relationship's.
 */
export function outsideValidWindow(
  validFrom: number | null | undefined,
  validTo: number | null | undefined,
  asOfEpochSeconds: number,
): boolean {
  return (
    (validFrom != null && validFrom > asOfEpochSeconds) ||
    (validTo != null && validTo < asOfEpochSeconds)
  );
}
