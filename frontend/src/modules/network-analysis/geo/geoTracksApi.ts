/**
 * Client for ``POST /network/geo/tracks``.
 *
 * A POST with named entity ids, and never a bounding box. That is the server's
 * rule and it is repeated here so nobody adds a convenience wrapper that takes
 * a viewport: a path intersects far more boxes than a point, so "which assets
 * moved through this box" is a strictly stronger positional oracle than
 * region-select and can be re-run with a shrinking box to reconstruct a
 * withheld asset's route. The pane asks about assets it already has ids for.
 *
 * Entities the caller's role may not know about are OMITTED from the response
 * rather than returned with a status, so ``tracks`` may be shorter than the id
 * list that was sent. Callers must key off what came back, never off what they
 * asked for.
 */

import { apiFetch } from "@/api/client";

/** Bucket size for the read. ``raw`` returns every observation. */
export type GeoTrackGranularity =
  "raw" | "minute" | "hour" | "day" | "month" | "year";

/**
 * Where a drawn path came from. Closed set, mirrored from
 * ``GEO_TRACK_PROVENANCES`` on the server.
 *
 * ``observed`` is the breadcrumbs themselves; ``supplied`` is real path
 * geometry that arrived with the source. A third class -- ``inferred``, a
 * sparse ping sequence snapped to a road network -- does not exist yet and must
 * not be added without a producer, a distinct visual encoding, and a legend
 * entry naming it. See ``geoTracks.ts``.
 */
export type GeoTrackProvenance = "observed" | "supplied" | "planned";

export type GeoTrackStatus =
  "ok" | "over_budget" | "no_binding" | "no_observations";

/** ``[timestamp, lon, lat]``. The timestamp is an ISO-8601 instant. */
export type GeoTrackPointTuple = [string, number, number];

export interface GeoTrackPathResponse {
  provenance: GeoTrackProvenance;
  start: string;
  end: string;
  /** ``[lon, lat]`` vertices, exactly as the source supplied them. */
  coordinates: [number, number][];
}

export interface GeoTrackSegmentResponse {
  datatable_id: string | null;
  source_kind?: "datatable" | "native";
  source_id?: string;
  /** Identifies the SOURCE RECORD this segment came from. A merged entity has
   *  one segment per contributing source, and they are never interleaved. */
  identity_filter_key: string;
  /** Observations dropped for being off the Earth (a unit reporting a bad fix).
   *  Surfaced so a dirty feed is visible rather than silently thinned. */
  out_of_range_points: number;
  unpaired_points?: number;
  points: GeoTrackPointTuple[];
  validity_points?: GeoTrackValidityPointResponse[];
  paths: GeoTrackPathResponse[];
}

export interface GeoTrackValidityPointResponse {
  valid_from: string;
  valid_to: string | null;
  observed_at: string;
  lon: number;
  lat: number;
  latitude_observation_id: string;
  longitude_observation_id: string;
  latitude_evidence: string;
  longitude_evidence: string;
  source_locator: Record<string, unknown> | null;
}

export interface GeoPlannedTrackSegmentResponse {
  plan_id: string;
  provider: string;
  /** Road-provider vertices timestamped by the approved route schedule. */
  points: GeoTrackPointTuple[];
}

export interface GeoTrackResponse {
  entity_id: string;
  entity_name?: string;
  entity_type: string;
  status: GeoTrackStatus;
  granularity: GeoTrackGranularity;
  /** The REAL count, including when ``status`` is ``over_budget`` and no
   *  points were returned. */
  point_count: number;
  point_budget: number;
  /** Set only when over budget. Guaranteed by the server to fit if retried. */
  suggested_granularity: GeoTrackGranularity | null;
  segments: GeoTrackSegmentResponse[];
  /** Approved future or replay plan. This is never represented as telemetry. */
  planned_segments?: GeoPlannedTrackSegmentResponse[];
}

export interface GeoTracksResult {
  /** The entities actually answered. Shorter than the request when the object
   *  policy withheld one. */
  entity_ids: string[];
  tracks: GeoTrackResponse[];
  start: string;
  end: string;
  granularity: GeoTrackGranularity;
  entity_cap: number;
  point_budget: number;
  provenances: GeoTrackProvenance[];
}

export interface GeoTracksRequest {
  projectId: string;
  entityIds: string[];
  /** ISO-8601 instants bounding the replay window. */
  start: string;
  end: string;
  granularity?: GeoTrackGranularity;
  signal?: AbortSignal;
}

const GRANULARITY_ORDER: GeoTrackGranularity[] = [
  "raw",
  "minute",
  "hour",
  "day",
  "month",
  "year",
];

/** One request has one bucket size, so use the coarsest entity suggestion. */
export function coarsestSuggestedGranularity(
  result: GeoTracksResult,
): GeoTrackGranularity | null {
  let selectedIndex = -1;
  for (const track of result.tracks) {
    if (track.status !== "over_budget" || !track.suggested_granularity) {
      continue;
    }
    selectedIndex = Math.max(
      selectedIndex,
      GRANULARITY_ORDER.indexOf(track.suggested_granularity),
    );
  }
  return selectedIndex >= 0 ? GRANULARITY_ORDER[selectedIndex] : null;
}

export function fetchGeoTracks(
  request: GeoTracksRequest,
): Promise<GeoTracksResult> {
  const { projectId, entityIds, start, end, granularity, signal } = request;
  const body: Record<string, unknown> = {
    project_id: projectId,
    entity_ids: entityIds,
    start,
    end,
  };
  if (granularity) body.granularity = granularity;
  return apiFetch<GeoTracksResult>("/network/geo/tracks", {
    method: "POST",
    body: JSON.stringify(body),
    signal,
  });
}

/** Retry once at the server-guaranteed bucket size; never return a prefix. */
export async function fetchGeoTracksWithGranularityFallback(
  request: GeoTracksRequest,
): Promise<GeoTracksResult> {
  const first = await fetchGeoTracks(request);
  const granularity = coarsestSuggestedGranularity(first);
  return granularity ? fetchGeoTracks({ ...request, granularity }) : first;
}
