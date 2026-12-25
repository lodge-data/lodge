import type { AssetKind } from "@/modules/workspace/api";
import type { AssetQualityStatus } from "@/modules/workspace/api";

/** Controlled filter state shared by the palette, the full search
 * page, and any future callers. Kept as immutable arrays so React
 * identity comparisons on the filter prop are cheap. */
export interface SearchFilters {
  kinds: AssetKind[];
  projectIds: string[];
  ownerIds: string[];
  tags: string[];
  glossaryTerms: string[];
  qualityStatuses: AssetQualityStatus[];
  includeArchived: boolean;
}

/** A facet key maps 1:1 to both a field on the filter object and a
 * bucket key returned by the server's /api/search/assets response.
 * The response mirrors the indexed field name, so one registry keeps
 * the two sides aligned. */
export type FacetKey =
  | "kinds"
  | "projectIds"
  | "ownerIds"
  | "tags"
  | "glossaryTerms"
  | "qualityStatuses";

export const EMPTY_FILTERS: SearchFilters = {
  kinds: [],
  projectIds: [],
  ownerIds: [],
  tags: [],
  glossaryTerms: [],
  qualityStatuses: [],
  includeArchived: false,
};

/** Pair a FacetKey with its server-side field name so the sidebar
 * doesn't hardcode strings that drift from the backend. */
export const FACET_FIELD_FOR_KEY: Record<FacetKey, string> = {
  kinds: "kind",
  projectIds: "project_id",
  ownerIds: "owner_id",
  tags: "tags",
  glossaryTerms: "glossary_terms",
  qualityStatuses: "quality_status",
};

export function hasAnyActive(f: SearchFilters): boolean {
  return (
    f.kinds.length > 0 ||
    f.projectIds.length > 0 ||
    f.ownerIds.length > 0 ||
    f.tags.length > 0 ||
    f.glossaryTerms.length > 0 ||
    f.qualityStatuses.length > 0 ||
    f.includeArchived
  );
}

export function countActive(f: SearchFilters): number {
  return (
    f.kinds.length +
    f.projectIds.length +
    f.ownerIds.length +
    f.tags.length +
    f.glossaryTerms.length +
    f.qualityStatuses.length +
    (f.includeArchived ? 1 : 0)
  );
}

/** Toggle a value in a facet bucket. Returns a new filter object —
 * never mutates. */
export function toggleFacetValue(
  filters: SearchFilters,
  key: FacetKey,
  value: string,
): SearchFilters {
  const current = filters[key] as string[];
  const next = current.includes(value)
    ? current.filter((v) => v !== value)
    : [...current, value];
  return { ...filters, [key]: next } as SearchFilters;
}

export function clearFacet(
  filters: SearchFilters,
  key: FacetKey,
): SearchFilters {
  return { ...filters, [key]: [] };
}

/** Serialize filters into URLSearchParams for routing + history.
 * Only non-empty facets are emitted so the URL stays readable. */
export function filtersToSearchParams(
  filters: SearchFilters,
  q: string,
): URLSearchParams {
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  for (const k of filters.kinds) params.append("kind", k);
  for (const p of filters.projectIds) params.append("project_id", p);
  for (const o of filters.ownerIds) params.append("owner_id", o);
  for (const t of filters.tags) params.append("tag", t);
  for (const g of filters.glossaryTerms) params.append("glossary_term", g);
  for (const status of filters.qualityStatuses) {
    params.append("quality_status", status);
  }
  if (filters.includeArchived) params.set("include_archived", "true");
  return params;
}

/** Inverse of `filtersToSearchParams` — reads the URL back into
 * state on mount / back-forward nav. Unknown `kind` values are
 * preserved as-is at this layer; the server rejects them with 422
 * which the page's error path surfaces, so invalid URLs can't
 * silently pass through into the filter state. */
export function filtersFromSearchParams(params: URLSearchParams): {
  q: string;
  filters: SearchFilters;
} {
  return {
    q: params.get("q") ?? "",
    filters: {
      kinds: params.getAll("kind") as AssetKind[],
      projectIds: params.getAll("project_id"),
      ownerIds: params.getAll("owner_id"),
      tags: params.getAll("tag"),
      glossaryTerms: params.getAll("glossary_term"),
      qualityStatuses: params.getAll("quality_status") as AssetQualityStatus[],
      includeArchived: params.get("include_archived") === "true",
    },
  };
}
