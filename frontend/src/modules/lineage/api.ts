import { apiFetch, readIdentityKey } from "@/api/client";
import { apiReadScope } from "@/api/readScope";
import { subscribeAuthBoundary } from "@/lib/authBoundary";
import type { AssetKind } from "@/modules/workspace/api";
import type {
  AssetLocator,
  AssetLocatorPayload,
} from "@/modules/workspace/assetLocators";

export type LineageDirection = "upstream" | "downstream" | "both";

export interface LineageNode {
  kind: AssetKind;
  id: string;
  depth: number;
  /** The project the node belongs to. ``null`` when the asset row is
   * missing (hard-deleted after the edge was recorded) OR when the
   * caller lacks access to the neighboring project — the server
   * redacts the id in the latter case so sibling-project UUIDs don't
   * leak to unauthorized callers. */
  project_id: string | null;
  /** Whether the caller has permission to reach ``project_id``. False
   * for neighbors in projects the caller doesn't own (and isn't admin
   * of). UI should render inaccessible nodes as a redacted
   * placeholder — the edge is visible, but name/link must not be. */
  accessible: boolean;
  /** User-facing display name resolved from the asset's per-kind
   * ``name_column`` (e.g. ``Document.title``, ``Entity.canonical_name``).
   * ``null`` when the asset row was deleted after the edge was
   * recorded OR when ``accessible`` is false — the server redacts
   * cross-project names to avoid leaking sibling-project metadata.
   * Renderers should fall back to a ``kind/shortId`` placeholder in
   * either case. */
  name: string | null;
  /** Serve URL for the asset's own picture, or null when it has none.
   * Batched with the graph; null for inaccessible neighbours along with
   * everything else about them. */
  avatar_url: string | null;
}

export interface LineageEdge {
  id: string;
  upstream_kind: AssetKind;
  upstream_id: string;
  downstream_kind: AssetKind;
  downstream_id: string;
  edge_type: string;
  edge_count: number;
  has_locator_provenance: boolean;
  granular_edge_sample_id: string | null;
}

export interface LineageResponse {
  origin: LineageNode;
  nodes: LineageNode[];
  edges: LineageEdge[];
  limits?: {
    depth: number;
    max_nodes: number | null;
    max_edges: number | null;
    max_ms: number;
    elapsed_ms: number;
    node_limit_reached: boolean;
    edge_limit_reached: boolean;
    time_limit_reached: boolean;
  };
}

export async function fetchAssetLineage(
  kind: AssetKind | "relationship",
  assetId: string,
  opts: {
    direction?: LineageDirection;
    depth?: number;
    maxNodes?: number;
    maxEdges?: number;
    maxMs?: number;
    signal?: AbortSignal;
  } = {},
): Promise<LineageResponse> {
  const params = new URLSearchParams();
  if (opts.direction) params.set("direction", opts.direction);
  if (opts.depth !== undefined) params.set("depth", String(opts.depth));
  if (opts.maxNodes !== undefined)
    params.set("max_nodes", String(opts.maxNodes));
  if (opts.maxEdges !== undefined)
    params.set("max_edges", String(opts.maxEdges));
  if (opts.maxMs !== undefined) params.set("max_ms", String(opts.maxMs));
  const qs = params.toString();
  return apiFetch<LineageResponse>(
    `/assets/${kind}/${assetId}/lineage${qs ? `?${qs}` : ""}`,
    { signal: opts.signal },
  );
}

/** How long a full upstream read is reused. Writes, branch and sign-in
 *  changes already end it early, through the read scope. */
const FULL_UPSTREAM_REUSE_MS = 60_000;
const fullUpstreamReads = new Map<string, { at: number; read: Promise<LineageResponse> }>();
// A signed-out session's chains are never kept for the next one.
subscribeAuthBoundary(() => fullUpstreamReads.clear());

function abortable<T>(read: Promise<T>, signal: AbortSignal | undefined): Promise<T> {
  if (!signal) return read;
  if (signal.aborted) return Promise.reject(signal.reason);
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(signal.reason);
    signal.addEventListener("abort", onAbort, { once: true });
    read.then(
      (value) => {
        signal.removeEventListener("abort", onAbort);
        resolve(value);
      },
      (error: unknown) => {
        signal.removeEventListener("abort", onAbort);
        reject(error);
      },
    );
  });
}

/**
 * Every upstream hop from an asset to its original sources, with no limit.
 * The value menu and the info page read the same chain, so one read serves
 * both: an aborted caller stops waiting, and the read goes on for the next.
 */
export function fetchFullUpstream(
  kind: AssetKind | "relationship",
  assetId: string,
  signal?: AbortSignal,
): Promise<LineageResponse> {
  const path = `/assets/${encodeURIComponent(kind)}/${encodeURIComponent(assetId)}/lineage?direction=upstream&full=true`;
  const key = `${apiReadScope()}:${readIdentityKey(path, {})}`;
  const now = Date.now();
  for (const [cachedKey, cached] of fullUpstreamReads) {
    if (now - cached.at >= FULL_UPSTREAM_REUSE_MS) fullUpstreamReads.delete(cachedKey);
  }
  let entry = fullUpstreamReads.get(key);
  if (!entry) {
    const read = apiFetch<LineageResponse>(path);
    entry = { at: now, read };
    fullUpstreamReads.set(key, entry);
    read.catch(() => {
      if (fullUpstreamReads.get(key)?.read === read) fullUpstreamReads.delete(key);
    });
  }
  return abortable(entry.read, signal);
}

export type TraceStatusCode =
  | "complete_path"
  | "partial_path"
  | "missing_producer"
  | "unauthorized_segment"
  | "stale_segment"
  | "deleted_segment"
  | "depth_limit"
  | "node_limit"
  | "time_limit"
  | "cycle";

export type TraceNodeState = "available" | "restricted" | "deleted";
export type TraceLocatorRole = "auto" | "source" | "target" | "either";

export interface TraceStatus {
  code: TraceStatusCode;
  severity: "info" | "warning" | "critical" | string;
  message: string;
  node_kind: AssetKind | null;
  node_id: string | null;
  edge_id: string | null;
}

export interface TraceNode extends LineageNode {
  state: TraceNodeState;
  staleness: "fresh" | "stale" | "upstream_pending" | "unknown";
  latest_materialization_id: string | null;
  latest_materialized_at: string | null;
  latest_run_id: string | null;
}

export interface TraceEvidence {
  kind: "lineage_edge";
  edge_id: string;
  edge_type: string;
  source_locator: AssetLocator | Record<string, unknown> | null;
  target_locator: AssetLocator | Record<string, unknown> | null;
  emitter_kind: string;
  model_id: string | null;
  conversation_id: string | null;
  created_by: string | null;
  created_at: string;
  ai_provenance: AiProvenance | null;
  /** Source snapshots that re-observed this edge (tabular row lineage). */
  source_snapshot_count: number;
  latest_source_transaction_id: string | null;
}

export interface AiProvenance {
  origin_class?: string | null;
  mark_type?: string | null;
  traceability?: string | null;
  action?: string | null;
  tool_name?: string | null;
  turn_index?: number | null;
  tool_call_id?: string | null;
  state_version?: string | number | null;
  affected_sheets?: (string | number | boolean)[];
  content_origin_class?: string | null;
  content_mark_type?: string | null;
  blob_etag?: string | null;
  pending_reextract?: boolean | null;
  replacements_count?: number | null;
  [key: string]: unknown;
}

export interface TraceEdge {
  id: string;
  upstream_kind: AssetKind;
  upstream_id: string;
  downstream_kind: AssetKind;
  downstream_id: string;
  edge_type: string;
  edge_count?: number;
  locator: AssetLocator | Record<string, unknown> | null;
  target_locator: AssetLocator | Record<string, unknown> | null;
  emitter_kind: string;
  model_id: string | null;
  conversation_id: string | null;
  created_by: string | null;
  created_at: string;
  ai_provenance: AiProvenance | null;
  evidence: TraceEvidence;
  status_codes: TraceStatusCode[];
  policy_taint: Record<string, unknown>[];
  policy_redacted: boolean;
}

export interface TraceLimits {
  depth: number;
  max_nodes: number;
  max_ms: number;
  elapsed_ms: number;
  depth_limit_reached: boolean;
  node_limit_reached: boolean;
  time_limit_reached: boolean;
}

export interface AssetTraceResponse {
  origin: TraceNode;
  nodes: TraceNode[];
  edges: TraceEdge[];
  statuses: TraceStatus[];
  limits: TraceLimits;
  direction: LineageDirection;
  locator: Record<string, unknown> | null;
}


export async function fetchAssetTrace(
  kind: AssetKind,
  assetId: string,
  opts: {
    direction?: LineageDirection;
    depth?: number;
    maxNodes?: number;
    maxMs?: number;
    locator?: Record<string, unknown> | null;
    locatorRole?: TraceLocatorRole;
  } = {},
): Promise<AssetTraceResponse> {
  const params = new URLSearchParams();
  if (opts.direction) params.set("direction", opts.direction);
  if (opts.depth !== undefined) params.set("depth", String(opts.depth));
  if (opts.maxNodes !== undefined)
    params.set("max_nodes", String(opts.maxNodes));
  if (opts.maxMs !== undefined) params.set("max_ms", String(opts.maxMs));
  if (opts.locator) params.set("locator", JSON.stringify(opts.locator));
  if (opts.locatorRole) params.set("locator_role", opts.locatorRole);
  const qs = params.toString();
  return apiFetch<AssetTraceResponse>(
    `/assets/${kind}/${assetId}/trace${qs ? `?${qs}` : ""}`,
  );
}


/** One row of the ``/citations`` endpoint. */
export interface Citation {
  edge_id: string;
  direction: "incoming" | "outgoing";
  other_kind: AssetKind;
  other_id: string;
  /** Display name of the cited/citing asset. ``null`` when the asset
   * row was deleted after the edge was recorded OR when ``accessible``
   * is false (cross-project redaction); render a redacted placeholder
   * rather than crashing in that case. */
  other_name: string | null;
  /** Policy-filtered display metadata for the accessible opposite endpoint. */
  other_metadata?: Record<string, unknown> | null;
  /** False when the other endpoint lives in a project the caller
   * can't reach. The citation row is still rendered ("citation
   * exists" is visible to the origin asset's owner) but the popover
   * must surface a redacted placeholder rather than the actual
   * name + click-through. Mirrors ``LineageNode.accessible``. */
  accessible: boolean;
  edge_type: string;
  locator: AssetLocator | Record<string, unknown> | null;
  target_locator: AssetLocator | Record<string, unknown> | null;
  emitter_kind: string;
  model_id: string | null;
  conversation_id: string | null;
  created_by: string | null;
}

export interface CitationsResponse {
  asset_kind: AssetKind;
  asset_id: string;
  citations: Citation[];
  limit?: number;
  offset?: number;
  has_more?: boolean;
}

export async function fetchAssetCitations(
  kind: AssetKind,
  assetId: string,
  opts: {
    direction?: "incoming" | "outgoing";
    emitterKind?: string;
    limit?: number;
    offset?: number;
  } = {},
): Promise<CitationsResponse> {
  const params = new URLSearchParams();
  if (opts.direction) params.set("direction", opts.direction);
  if (opts.emitterKind) params.set("emitter_kind", opts.emitterKind);
  if (opts.limit !== undefined) params.set("limit", String(opts.limit));
  if (opts.offset !== undefined) params.set("offset", String(opts.offset));
  const qs = params.toString();
  return apiFetch<CitationsResponse>(
    `/assets/${kind}/${assetId}/citations${qs ? `?${qs}` : ""}`,
  );
}

export interface CitationCorrectionCreate {
  note?: string | null;
}

export interface CitationCorrection {
  id: string;
  edge_id: string;
  note: string | null;
  created_by: string | null;
}

/** Lineage redesign: file a "this citation is wrong" attestation.
 *
 * Snapshots the current edge state into ``asset_edge_corrections``
 * so admin review can mine the disagreement signal. The edge
 * itself stays unchanged — the row's existence is the load-bearing
 * signal; the optional ``note`` carries the user's own words for
 * triage. */
export async function postCitationCorrection(
  edgeId: string,
  body: CitationCorrectionCreate,
): Promise<CitationCorrection> {
  return apiFetch<CitationCorrection>(`/citations/${edgeId}/corrections`, {
    method: "POST",
    body: JSON.stringify(body),
    headers: { "Content-Type": "application/json" },
  });
}

/** Body of ``POST /api/citations``. The locator fields are optional:
 * the cite-button dialog records the citation without a locator, and
 * the per-kind pickers fill in ``cited_locator`` when the user opts
 * into "Add location". */
export interface CitationCreate {
  citing_asset: { kind: AssetKind; id: string };
  cited_asset: { kind: AssetKind; id: string };
  edge_type: string;
  citing_locator?: AssetLocatorPayload;
  cited_locator?: AssetLocatorPayload;
}

export interface CitationUpdate {
  cited_asset?: { kind: AssetKind; id: string };
  edge_type?: string;
  citing_locator?: AssetLocatorPayload | null;
  cited_locator?: AssetLocatorPayload | null;
}

/** Response from ``POST /api/citations`` — the new edge row.
 * Mirrors backend ``AssetEdgeRead``. ``locator`` is the cited-side
 * locator; ``edge_metadata.target_locator`` is the citing-side
 * locator. */
export interface CitationCreated {
  id: string;
  upstream_kind: AssetKind;
  upstream_id: string;
  downstream_kind: AssetKind;
  downstream_id: string;
  edge_type: string;
  edge_metadata: Record<string, unknown> | null;
  locator: AssetLocator | Record<string, unknown> | null;
  emitter_kind: string;
  created_by: string | null;
  created_at: string;
}

/** Assert a user-driven citation from one asset to another. Auth
 * is enforced server-side on the citing asset's project; cross-
 * project pairs are rejected (400) in v1. */
export async function postCitation(
  body: CitationCreate,
): Promise<CitationCreated> {
  return apiFetch<CitationCreated>("/citations", {
    method: "POST",
    body: JSON.stringify(body),
    headers: { "Content-Type": "application/json" },
  });
}

export async function patchCitation(
  edgeId: string,
  body: CitationUpdate,
): Promise<CitationCreated> {
  return apiFetch<CitationCreated>(`/citations/${edgeId}`, {
    method: "PATCH",
    body: JSON.stringify(body),
    headers: { "Content-Type": "application/json" },
  });
}

export async function deleteCitation(edgeId: string): Promise<void> {
  await apiFetch<void>(`/citations/${edgeId}`, {
    method: "DELETE",
  });
}

/** Citation-category edge-type names visible to the caller. The
 * cite-button dropdown reads this to populate its selector. */
export async function fetchCitationEdgeTypes(): Promise<string[]> {
  const res = await apiFetch<{ edge_types: string[] }>("/citations/edge-types");
  return res.edge_types;
}
