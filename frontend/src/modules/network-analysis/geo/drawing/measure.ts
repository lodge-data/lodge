/**
 * Polygon measurement — area and perimeter for a drawn region.
 *
 * ``formatAreaKm2`` / ``formatLengthKm`` are carried over verbatim from
 * ``fe8b75463^:frontend/src/modules/geographic/measure.ts``.
 *
 * The measurement itself is NOT carried over. That version called
 * ``@turf/turf``, which is no longer a dependency of this frontend, and
 * pulling a general geospatial toolkit back in to compute two numbers is a
 * bundle cost the geographic pane should not pay. The two formulas below are
 * the ones turf implements: Chamberlain & Duquette's spherical ring area, and
 * a haversine walk for the perimeter. Both operate on the sphere rather than
 * on the raw degrees, because a planar area in square degrees is not a
 * quantity anybody can act on.
 */

import type { LngLat } from "./types";

/** Same authalic radius turf uses, so the numbers match the retired UI. */
const EARTH_RADIUS_M = 6378137;

const DEG_TO_RAD = Math.PI / 180;

export interface PolygonMeasurement {
  /** km² — convenient for human display. */
  areaKm2: number;
  /** Perimeter in km. */
  perimeterKm: number;
}

export function measureRing(ring: readonly LngLat[]): PolygonMeasurement {
  return {
    areaKm2: sphericalRingAreaM2(ring) / 1_000_000,
    perimeterKm: ringPerimeterM(ring) / 1_000,
  };
}

/**
 * Absolute spherical area of a closed ring, in square metres.
 *
 * Chamberlain & Duquette: each vertex contributes the longitude sweep of its
 * neighbours weighted by the sine of its own latitude. The sign is the
 * winding, which drawing does not constrain, so the magnitude is returned.
 */
export function sphericalRingAreaM2(ring: readonly LngLat[]): number {
  const count = ring.length;
  if (count < 4) return 0;
  // The closing position repeats the first; walking it would double-count one
  // vertex's contribution.
  const n = count - 1;
  let total = 0;
  for (let i = 0; i < n; i += 1) {
    const lower = ring[(i - 1 + n) % n];
    const middle = ring[i];
    const upper = ring[(i + 1) % n];
    total += (upper[0] * DEG_TO_RAD - lower[0] * DEG_TO_RAD) * Math.sin(middle[1] * DEG_TO_RAD);
  }
  return Math.abs((total * EARTH_RADIUS_M * EARTH_RADIUS_M) / 2);
}

/** Great-circle length of the ring, in metres. */
export function ringPerimeterM(ring: readonly LngLat[]): number {
  let total = 0;
  for (let i = 0; i + 1 < ring.length; i += 1) {
    total += haversineM(ring[i], ring[i + 1]);
  }
  return total;
}

function haversineM(a: LngLat, b: LngLat): number {
  const dLat = (b[1] - a[1]) * DEG_TO_RAD;
  const dLon = (b[0] - a[0]) * DEG_TO_RAD;
  const lat1 = a[1] * DEG_TO_RAD;
  const lat2 = b[1] * DEG_TO_RAD;
  const h =
    Math.sin(dLat / 2) ** 2 + Math.sin(dLon / 2) ** 2 * Math.cos(lat1) * Math.cos(lat2);
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
}

export function formatAreaKm2(value: number): string {
  if (!Number.isFinite(value) || value < 0) return "—";
  if (value >= 100) return `${value.toFixed(0)} km²`;
  if (value >= 1) return `${value.toFixed(1)} km²`;
  if (value >= 0.01) return `${value.toFixed(2)} km²`;
  // Sub-hectare polygons read better in m².
  return `${(value * 1_000_000).toFixed(0)} m²`;
}

export function formatLengthKm(value: number): string {
  if (!Number.isFinite(value) || value < 0) return "—";
  if (value >= 100) return `${value.toFixed(0)} km`;
  if (value >= 1) return `${value.toFixed(1)} km`;
  return `${(value * 1000).toFixed(0)} m`;
}
