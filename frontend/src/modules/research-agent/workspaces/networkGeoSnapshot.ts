import { safeName } from "./NetworkWorkspace-snapshot";
import { isGeoRegionTone } from "@/modules/network-analysis/geo/drawing/types";

export const SNAPSHOT_GEO_REGION_KEY = "geo_region";
export const SNAPSHOT_GEO_REGION_OMITTED_KEY = "geo_region_omitted";
export const SNAPSHOT_GEO_REGION_MAX_RINGS = 32;
export const SNAPSHOT_GEO_REGION_MAX_VERTICES = 2_000;
export const SNAPSHOT_GEO_REGION_MAX_BYTES = 64 * 1024;
export const SNAPSHOT_GEO_COORDINATE_DECIMALS = 6;
export const SNAPSHOT_DRAWN_ZONES_MAX = 20;

function roundCoordinate(value: number): number {
  const factor = 10 ** SNAPSHOT_GEO_COORDINATE_DECIMALS;
  return Math.round(value * factor) / factor;
}

function boundRing(ring: unknown, budget: { remaining: number }): number[][] | null {
  if (!Array.isArray(ring) || ring.length < 4 || ring.length > budget.remaining) return null;
  budget.remaining -= ring.length;
  const out: number[][] = [];
  for (const position of ring) {
    if (!Array.isArray(position) || position.length < 2) return null;
    const [longitude, latitude] = position as unknown[];
    if (typeof longitude !== "number" || typeof latitude !== "number") return null;
    if (!Number.isFinite(longitude) || !Number.isFinite(latitude)) return null;
    if (longitude < -180 || longitude > 180 || latitude < -90 || latitude > 90) return null;
    out.push([roundCoordinate(longitude), roundCoordinate(latitude)]);
  }
  const first = out[0];
  const last = out[out.length - 1];
  return first[0] === last[0] && first[1] === last[1] ? out : null;
}

export function boundGeoRegionForSnapshot(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const geometry = value as Record<string, unknown>;
  const type = geometry.type;
  if (type !== "Polygon" && type !== "MultiPolygon") return null;
  const coordinates = geometry.coordinates;
  if (!Array.isArray(coordinates) || coordinates.length === 0) return null;
  const polygons = type === "MultiPolygon" ? coordinates : [coordinates];
  const budget = { remaining: SNAPSHOT_GEO_REGION_MAX_VERTICES };
  const bounded: number[][][][] = [];
  let ringCount = 0;
  for (const polygon of polygons) {
    if (!Array.isArray(polygon) || polygon.length === 0) return null;
    const rings: number[][][] = [];
    for (const ring of polygon) {
      ringCount += 1;
      if (ringCount > SNAPSHOT_GEO_REGION_MAX_RINGS) return null;
      const next = boundRing(ring, budget);
      if (!next) return null;
      rings.push(next);
    }
    bounded.push(rings);
  }
  const region = { type, coordinates: type === "MultiPolygon" ? bounded : bounded[0] };
  return JSON.stringify(region).length <= SNAPSHOT_GEO_REGION_MAX_BYTES ? region : null;
}

export function boundDrawnZonesForSnapshot(value: unknown): Record<string, unknown>[] {
  if (!Array.isArray(value)) return [];
  const zones: Record<string, unknown>[] = [];
  for (const raw of value.slice(0, SNAPSHOT_DRAWN_ZONES_MAX)) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    const zone = raw as Record<string, unknown>;
    const geometry = boundGeoRegionForSnapshot(zone.geometry);
    if (!geometry || geometry.type !== "Polygon") continue;
    if (typeof zone.id !== "string" || !zone.id) continue;
    const bounded: Record<string, unknown> = {
      id: zone.id.slice(0, 128),
      name: safeName(zone.name),
      geometry,
      use_as_filter: zone.use_as_filter === true,
    };
    if (isGeoRegionTone(zone.tone)) bounded.tone = zone.tone;
    zones.push(bounded);
  }
  return zones;
}
