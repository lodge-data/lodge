import { apiFetch } from "@/api/client";
import { defineText, type LocalizedText } from "@/lib/i18n";

// Client for /admin/ontology/extraction-reviews: document extractions held for
// review before anything reaches the graph.

export type ExtractionReviewMode = "off" | "hold";

export type ExtractionReviewStatus =
  "pending" | "accepted" | "partially_accepted" | "rejected" | "superseded";

export interface ExtractionReviewOutcome {
  entities_created: number;
  entities_merged: number;
  relationships_created: number;
  decision_run_id: string | null;
  resolution: {
    queued_run_ids: string[];
    already_active_contract_ids: string[];
    not_queued: Array<{ contract_id: string; reason: string }>;
  } | null;
}

export interface ExtractionReviewSummary {
  id: string;
  project_id: string;
  document_id: string;
  document_name: string;
  projection_run_id: string | null;
  status: ExtractionReviewStatus;
  records_count: number;
  relations_count: number;
  excluded_count: number;
  extractor: { model: string; prompt_version: string };
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string | null;
  extracted_at: string | null;
  outcome?: ExtractionReviewOutcome | null;
}

export interface ReviewEvidence {
  quote: string;
  page_number: number | null;
  located: boolean;
}

export interface ReviewEntityItem {
  key: string;
  record_id: string;
  name: string;
  entity_type: string;
  aliases: string[];
  roles: string[];
  properties: Array<{ name: string; value: string }>;
  evidence: ReviewEvidence[];
}

export interface ReviewEndpoint {
  key: string | null;
  name: string;
}

export interface ReviewRelationItem {
  key: string;
  subject: ReviewEndpoint;
  predicate: string;
  object: ReviewEndpoint;
  polarity: "asserted" | "negated" | "uncertain";
  qualifiers: Array<{ name: string; value: string }>;
  evidence: ReviewEvidence[];
}

export interface ExtractionReviewDetail extends ExtractionReviewSummary {
  excluded: string[];
  scope: {
    allowed_entity_types: string[];
    allowed_relationship_types: string[];
    project_relationships: boolean;
  };
  entity_groups: Array<{ entity_type: string; items: ReviewEntityItem[] }>;
  relations: ReviewRelationItem[];
  unparsed_count: number;
}

export interface ExtractionReviewPage {
  items: ExtractionReviewSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface BulkDecisionResult {
  id: string;
  status?: ExtractionReviewStatus;
  error?: string;
}

export type StatusFilter = ExtractionReviewStatus | "all";

export const STATUS_OPTIONS: ReadonlyArray<{
  value: StatusFilter;
  label: LocalizedText;
}> = [
  { value: "pending", label: defineText("Pending") },
  { value: "accepted", label: defineText("Accepted") },
  { value: "partially_accepted", label: defineText("Partially accepted") },
  { value: "rejected", label: defineText("Rejected") },
  { value: "superseded", label: defineText("Superseded") },
  { value: "all", label: defineText("All statuses") },
];

/** The server decides at most this many reviews per bulk request. */
export const BULK_BATCH_SIZE = 25;

const BASE = "/admin/ontology/extraction-reviews";

export function fetchExtractionReviewMode(
  projectId: string,
  signal?: AbortSignal,
): Promise<{ project_id: string; mode: ExtractionReviewMode }> {
  return apiFetch(`${BASE}/settings?project_id=${projectId}`, { signal });
}

export function saveExtractionReviewMode(
  projectId: string,
  mode: ExtractionReviewMode,
): Promise<{ project_id: string; mode: ExtractionReviewMode }> {
  return apiFetch(`${BASE}/settings`, {
    method: "PUT",
    body: JSON.stringify({ project_id: projectId, mode }),
  });
}

export function fetchExtractionReviews(
  projectId: string,
  {
    status,
    offset,
    limit,
    signal,
  }: {
    status: ExtractionReviewStatus | "all";
    offset: number;
    limit: number;
    signal?: AbortSignal;
  },
): Promise<ExtractionReviewPage> {
  const params = new URLSearchParams({
    project_id: projectId,
    limit: String(limit),
    offset: String(offset),
  });
  if (status !== "all") params.set("status", status);
  return apiFetch(`${BASE}?${params}`, { signal });
}

export function fetchExtractionReview(
  reviewId: string,
  signal?: AbortSignal,
): Promise<ExtractionReviewDetail> {
  return apiFetch(`${BASE}/${reviewId}`, { signal });
}

export function acceptExtractionReview(
  reviewId: string,
  body: { exclude: string[]; note: string | null },
): Promise<ExtractionReviewSummary> {
  return apiFetch(`${BASE}/${reviewId}/accept`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function rejectExtractionReview(
  reviewId: string,
  note: string | null,
): Promise<ExtractionReviewSummary> {
  return apiFetch(`${BASE}/${reviewId}/reject`, {
    method: "POST",
    body: JSON.stringify({ note }),
  });
}

export function bulkDecideExtractionReviews(
  projectId: string,
  ids: string[],
  decision: "accept" | "reject",
): Promise<{ results: BulkDecisionResult[] }> {
  return apiFetch(`${BASE}/bulk`, {
    method: "POST",
    body: JSON.stringify({ project_id: projectId, ids, decision }),
  });
}

/** Status chip tone for a review status. */
export function reviewStatusTone(
  status: ExtractionReviewStatus,
): "warning" | "success" | "danger" | "neutral" {
  if (status === "pending") return "warning";
  if (status === "accepted" || status === "partially_accepted")
    return "success";
  if (status === "rejected") return "danger";
  return "neutral";
}

/**
 * What accepting with ``excluded`` would write: relations dropped with an
 * excluded endpoint, and the included out of total items for the button.
 */
export function reviewSelection(
  detail: Pick<
    ExtractionReviewDetail,
    "records_count" | "relations_count" | "relations"
  >,
  excluded: ReadonlySet<string>,
): { cascaded: Set<string>; included: number; total: number } {
  const cascaded = cascadedRelationKeys(detail.relations, excluded);
  const total = detail.records_count + detail.relations_count;
  return { cascaded, included: total - excluded.size - cascaded.size, total };
}

/** Relations dropped together with an excluded endpoint entity. */
export function cascadedRelationKeys(
  relations: ReviewRelationItem[],
  excluded: ReadonlySet<string>,
): Set<string> {
  const cascaded = new Set<string>();
  for (const relation of relations) {
    if (excluded.has(relation.key)) continue;
    const subject = relation.subject.key;
    const object = relation.object.key;
    if (
      (subject !== null && excluded.has(subject)) ||
      (object !== null && excluded.has(object))
    ) {
      cascaded.add(relation.key);
    }
  }
  return cascaded;
}
