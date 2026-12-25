import { apiFetch } from "@/api/client";
import type { AssetKind, AssetQualityStatus } from "@/modules/workspace/api";

/** One hit in the cmd-K palette result list. Shape mirrors
 * `backend.modules.search.service.SearchHit` 1:1 (the service layer
 * flattens the dataclass into this shape before response). */
export interface AssetSearchHit {
  id: string;
  kind: AssetKind;
  name: string;
  description: string;
  project_id: string | null;
  owner_id: string | null;
  tags: string[];
  glossary_terms: string[];
  quality_status: AssetQualityStatus;
  archived_at: string | null;
  score: number;
}

export interface AssetSearchFacetBucket {
  key: string;
  count: number;
}

export interface AssetSearchResponse {
  total: number;
  hits: AssetSearchHit[];
  facets: Record<string, AssetSearchFacetBucket[]>;
}

export interface AssetSearchParams {
  q: string;
  kinds?: AssetKind[];
  projectIds?: string[];
  ownerIds?: string[];
  tags?: string[];
  glossaryTerms?: string[];
  qualityStatuses?: AssetQualityStatus[];
  includeArchived?: boolean;
  size?: number;
  from?: number;
  signal?: AbortSignal;
}

export interface SearchClickPayload {
  q: string;
  clicked_kind: AssetKind;
  clicked_id: string;
  /** 1-indexed rank in the visible result list. */
  clicked_rank: number;
  project_id?: string | null;
}

/** Fire-and-forget click emission. Never throws — click analytics
 * must not block the user's navigation. A transient server error
 * surfaces as a console warning only. */
export function recordSearchClick(payload: SearchClickPayload): void {
  apiFetch("/search/clicks", {
    method: "POST",
    body: JSON.stringify(payload),
  }).catch((err) => {
    // Swallow — admin analytics writes are best-effort. Log at
    // debug so it's discoverable in dev without cluttering the
    // console for normal users.
    if (typeof console !== "undefined") {
      console.debug("search click emission failed", err);
    }
  });
}

/** Run a cross-asset search against GET /api/search/assets. Throws
 * on HTTP error; callers decide whether to render empty state or a
 * toast on failure. */
export async function searchAssets(
  params: AssetSearchParams,
): Promise<AssetSearchResponse> {
  const search = new URLSearchParams();
  if (params.q) search.set("q", params.q);
  for (const k of params.kinds ?? []) search.append("kind", k);
  for (const p of params.projectIds ?? []) search.append("project_id", p);
  for (const o of params.ownerIds ?? []) search.append("owner_id", o);
  for (const t of params.tags ?? []) search.append("tag", t);
  for (const g of params.glossaryTerms ?? []) search.append("glossary_term", g);
  for (const status of params.qualityStatuses ?? []) {
    search.append("quality_status", status);
  }
  if (params.includeArchived) search.set("include_archived", "true");
  if (params.size !== undefined) search.set("size", String(params.size));
  if (params.from !== undefined) search.set("from", String(params.from));
  // apiFetch prepends BASE_URL (defaults to ``/api``) so the path
  // here is the sub-path only — ``/search/assets``. The full
  // literal ``/api/search/assets`` here would hit
  // ``/api/api/search/assets`` and 404.
  return apiFetch<AssetSearchResponse>(`/search/assets?${search.toString()}`, {
    signal: params.signal,
  });
}
