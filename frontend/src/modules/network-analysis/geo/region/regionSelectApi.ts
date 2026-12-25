/**
 * Client for the geographic region endpoints.
 *
 * ``POST /network/geo/region-select`` takes the drawn ring in a request body
 * rather than a query string: a traced boundary does not survive a URL, and
 * the server's own decoder documents the 4 KB query ceiling that forces the
 * POST. The pane's existing entity-type / mention-count / property filters
 * travel with it, so a region select answers the same question the map is
 * already showing rather than a wider one.
 */

import { apiFetch } from "@/api/client";
import {
  serializePropertyFilterParams,
  type PropertyFilterValue,
} from "@/lib/propertyFilterParams";
import type { LngLat } from "../drawing/types";

export interface RegionSelectRequest {
  projectId: string;
  polygon: { type: "Polygon"; coordinates: LngLat[][] };
  entityTypes?: string[];
  minMentionCount?: number;
  propertyFilters?: Record<string, PropertyFilterValue>;
  signal?: AbortSignal;
}

export interface RegionSelectResult {
  entity_ids: string[];
  count: number;
  by_type: Record<string, number>;
  candidate_count: number;
  candidate_cap: number;
  result_cap: number;
  /** True when either cap clipped the answer. The panel must say so. */
  truncated: boolean;
  /** True when the server repaired a self-intersecting ring before testing. */
  polygon_repaired: boolean;
}

export function selectRegion(request: RegionSelectRequest): Promise<RegionSelectResult> {
  const {
    projectId,
    polygon,
    entityTypes,
    minMentionCount,
    propertyFilters,
    signal,
  } = request;
  const body: Record<string, unknown> = {
    project_id: projectId,
    polygon,
    prop: serializePropertyFilterParams(propertyFilters),
  };
  const types = (entityTypes ?? []).filter(Boolean);
  if (types.length > 0) body.entity_types = types;
  if (minMentionCount && minMentionCount > 1) body.min_mention_count = minMentionCount;
  return apiFetch<RegionSelectResult>("/network/geo/region-select", {
    method: "POST",
    body: JSON.stringify(body),
    signal,
  });
}

/** Per-type placement outcomes. Answers "why is this facility not on the map". */
export interface GeoPlacementTypeReport {
  bound: boolean;
  binding_kind: string | null;
  /**
   * Entities of this type, whether or not a placement pass has reached them.
   * This is the denominator: the four status counts describe only entities
   * already visited, so a binding saved with placement deferred sums them all
   * to zero and would read as "nothing to place" rather than "not done yet".
   */
  entities: number;
  placed: number;
  out_of_range: number;
  unparsed: number;
  missing: number;
  reasons: Record<string, number>;
}

export interface GeoPlacementReport {
  by_type: Record<string, GeoPlacementTypeReport>;
  totals: {
    entities: number;
    placed: number;
    out_of_range: number;
    unparsed: number;
    missing: number;
    unplaceable: number;
    bound_types: number;
  };
}

export function fetchGeoPlacementReport(
  projectId: string,
  signal?: AbortSignal,
): Promise<GeoPlacementReport> {
  const params = new URLSearchParams({ project_id: projectId });
  return apiFetch<GeoPlacementReport>(`/network/geo/placement-report?${params}`, {
    signal,
  });
}

/** Entities of this type that carry a coordinate, as a 0..1 fraction. */
export function placementFraction(report: GeoPlacementTypeReport): number {
  const total = placementTotal(report);
  if (total <= 0) return 0;
  return report.placed / total;
}

/**
 * Entities of this type the binding covers, placed or not.
 *
 * ``entities`` rather than the sum of the status counts. The two agree once a
 * placement pass has finished, and they diverge in exactly the case worth
 * showing: a binding saved above the inline cap places in resumable slices, so
 * until it completes the status counts describe only the slices already done.
 * Summing them would report "0 of 0 entities placed" for a type with tens of
 * thousands waiting, which reads as nothing to do rather than a job to finish.
 *
 * Falls back to the status sum when ``entities`` is absent, so a client running
 * against an older API shows what it used to rather than an empty bar.
 */
export function placementTotal(report: GeoPlacementTypeReport): number {
  const visited =
    report.placed + report.out_of_range + report.unparsed + report.missing;
  return report.entities ?? visited;
}
