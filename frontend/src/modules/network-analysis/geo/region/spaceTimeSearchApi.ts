import { apiFetch } from "@/api/client";
import type { LngLat } from "../drawing/types";

export interface SpaceTimeInterval {
  start: string;
  end: string;
  inside_observations: number;
  precision: "observed" | "bracketed_crossing";
  focus: { longitude: number; latitude: number } | null;
}

export interface SpaceTimeResult {
  entity_id: string;
  entity_name: string | null;
  entity_type: string;
  intervals: SpaceTimeInterval[];
}

export interface SpaceTimeSearchResponse {
  run_id: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  progress: { stage?: string; completed?: number; total?: number };
  error: string | null;
  results: SpaceTimeResult[];
  entity_ids: string[];
  count: number;
  searched: number;
}

export function getSpaceTimeSearch(runId: string): Promise<SpaceTimeSearchResponse> {
  return apiFetch(`/network/geo/space-time-search/${runId}`);
}

export function cancelSpaceTimeSearch(runId: string): Promise<SpaceTimeSearchResponse> {
  return apiFetch(`/network/geo/space-time-search/${runId}/cancel`, { method: "POST" });
}

export function searchSpaceTime(input: {
  projectId: string;
  polygon: { type: "Polygon"; coordinates: LngLat[][] };
  startEpochSeconds: number;
  endEpochSeconds: number;
  entityTypes?: string[];
}): Promise<SpaceTimeSearchResponse> {
  return apiFetch("/network/geo/space-time-search", {
    method: "POST",
    body: JSON.stringify({
      project_id: input.projectId,
      polygon: input.polygon,
      start: new Date(input.startEpochSeconds * 1_000).toISOString(),
      end: new Date(input.endEpochSeconds * 1_000).toISOString(),
      granularity: "raw",
      entity_types: input.entityTypes ?? [],
    }),
  });
}
