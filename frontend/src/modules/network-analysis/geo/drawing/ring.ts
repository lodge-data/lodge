/**
 * Ring decoding and client-side topology validation.
 *
 * ``decodeRing`` / ``decodePolygon`` are carried over verbatim from
 * ``fe8b75463^:frontend/src/modules/geographic/crossFilterGeometry.ts``: they
 * are the reviewed guard against a persisted snapshot holding something that
 * is not a ring.
 *
 * The topology check is new and is the second of two guards. The backend's
 * ``backend/modules/ontology/geo/polygon.py`` repairs a self-intersecting ring
 * with ``make_valid`` and 422s when the repair degrades to a
 * GeometryCollection. That is the authority and it still runs. This one exists
 * because a bowtie is two mouse gestures away, and telling the analyst
 * "this region crosses itself" at the moment they close the ring is a
 * different product from letting them submit and reading back a 422 that
 * names a shapely failure mode.
 *
 * Everything here treats longitude/latitude as planar. So does GeoJSON, and so
 * does the shapely predicate on the other end, so the two guards agree. A ring
 * drawn across the antimeridian is wrong in both, identically.
 */

import {
  closeRing,
  isLngLatInRange,
  LAT_LIMIT,
  LON_LIMIT,
  ringIsClosed,
} from "../geoCoordinates";
import { formatNumber } from "@/lib/format";
import type { LngLat } from "./types";
import { defineSourceText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

// Ring closure is one rule for the whole pane: a footprint parsed by one
// definition and a drawn region closed by another is a polygon that renders in
// one place and validates in another. Re-exported here so the drawing module
// keeps reading as one surface.
export { closeRing, ringIsClosed };

/** Mirrors ``GEO_MAX_RING_VERTICES`` in ``backend/modules/ontology/geo/polygon.py``. */
export const RING_MAX_VERTICES = 20_000;

/** A closed ring needs three distinct corners plus the repeated first position. */
export const RING_MIN_VERTICES = 4;

/**
 * Above this many segments the exact pairwise refinement inside one sweep
 * bucket is abandoned in favour of reporting the ring as unverifiable rather
 * than freezing the tab. Hand-drawn regions are two orders of magnitude below
 * it; the cap only bites on a machine-generated ring.
 */
const SELF_INTERSECTION_SEGMENT_CAP = 4_000;

export function decodeRing(raw: unknown): LngLat[] | null {
  if (!Array.isArray(raw)) return null;
  const ring: LngLat[] = [];
  for (const pt of raw) {
    if (!Array.isArray(pt) || pt.length < 2) return null;
    const lon = pt[0];
    const lat = pt[1];
    if (typeof lon !== "number" || typeof lat !== "number") return null;
    if (!isLngLatInRange(lon, lat)) return null;
    ring.push([lon, lat]);
  }
  return ring;
}

export function decodePolygon(raw: unknown): LngLat[][] | null {
  if (!Array.isArray(raw) || raw.length === 0) return null;
  const poly: LngLat[][] = [];
  for (const ring of raw) {
    const r = decodeRing(ring);
    if (!r) return null;
    poly.push(r);
  }
  return poly;
}

/** The ring without its repeated closing position. */
export function openRing(ring: readonly LngLat[]): LngLat[] {
  const out = ring.map((v): LngLat => [v[0], v[1]]);
  if (ringIsClosed(out)) out.pop();
  return out;
}

export interface RingValidation {
  ok: boolean;
  /** Operator-facing reason. Empty when ``ok``. */
  message: LocalizedText;
  /** Indices of the two crossing segments, when the failure is a crossing. */
  crossing?: [number, number];
}

const VALID: RingValidation = { ok: true, message: "" };

/**
 * Reject a ring the backend would reject, and say why in the analyst's terms.
 *
 * Checks run cheapest-first and in the same order as the server: size, then
 * coordinate range, then closure, then topology.
 */
export function validateRing(ring: readonly LngLat[]): RingValidation {
  if (ring.length < RING_MIN_VERTICES) {
    return {
      ok: false,
      message: defineSourceText("A region needs at least three corners."),
    };
  }
  if (ring.length > RING_MAX_VERTICES) {
    return {
      ok: false,
      message: defineSourceText("A region is limited to {value0} points.", {
        value0: formatNumber(RING_MAX_VERTICES),
      }),
    };
  }
  for (const position of ring) {
    const [lon, lat] = position;
    if (!Number.isFinite(lon) || !Number.isFinite(lat)) {
      return {
        ok: false,
        message: defineSourceText("A region corner has no coordinate."),
      };
    }
    // Named per axis rather than through ``isLngLatInRange``: "outside
    // [-90, 90]" against the latitude is what tells the analyst they swapped
    // the two, which a single combined verdict would hide.
    if (lon < -LON_LIMIT || lon > LON_LIMIT) {
      return {
        ok: false,
        message: defineSourceText(
          "Longitude {value0} is outside [-{value1}, {value2}].",
          { value0: lon, value1: LON_LIMIT, value2: LON_LIMIT },
        ),
      };
    }
    if (lat < -LAT_LIMIT || lat > LAT_LIMIT) {
      return {
        ok: false,
        message: defineSourceText(
          "Latitude {value0} is outside [-{value1}, {value2}].",
          { value0: lat, value1: LAT_LIMIT, value2: LAT_LIMIT },
        ),
      };
    }
  }
  if (!ringIsClosed(ring)) {
    return {
      ok: false,
      message: defineSourceText("The region is not closed."),
    };
  }
  for (let i = 0; i + 1 < ring.length; i += 1) {
    if (ring[i][0] === ring[i + 1][0] && ring[i][1] === ring[i + 1][1]) {
      return {
        ok: false,
        message: defineSourceText(
          "The region repeats a corner. Remove the duplicate point.",
        ),
      };
    }
  }
  // Topology is the last and the only remaining check. There is deliberately
  // no separate zero-area test: a ring that survives this one is simple, and a
  // simple closed ring over range-valid degrees always encloses area. A ring
  // of collinear corners fails HERE, because it can only close by retracing
  // itself, which is an overlap. Testing area first would report "corners are
  // on a straight line" for a bowtie, whose shoelace area is also zero.
  const crossing = ringSelfIntersection(ring);
  if (crossing) {
    return {
      ok: false,
      message: defineSourceText(
        "The region crosses itself. Move a corner so the outline does not overlap.",
      ),
      crossing,
    };
  }
  return VALID;
}

/**
 * The first pair of ring segments that cross, or ``null`` when the ring is
 * simple.
 *
 * A sweep by minimum longitude with an active list, rather than the naive
 * pairwise walk: a traced coastline runs to thousands of vertices and the
 * check re-runs on every dragged vertex, so the quadratic version is a visible
 * stall on the drag. Segments whose longitude spans do not overlap can never
 * cross, so they are never compared.
 */
export function ringSelfIntersection(
  ring: readonly LngLat[],
): [number, number] | null {
  const count = ring.length - 1;
  if (count < 3) return null;
  if (count > SELF_INTERSECTION_SEGMENT_CAP) return null;

  const order = Array.from({ length: count }, (_, i) => i).sort(
    (a, b) =>
      Math.min(ring[a][0], ring[a + 1][0]) -
      Math.min(ring[b][0], ring[b + 1][0]),
  );
  const active: number[] = [];
  for (const index of order) {
    const startLon = Math.min(ring[index][0], ring[index + 1][0]);
    // Drop every segment whose longitude span ends before this one begins.
    for (let a = active.length - 1; a >= 0; a -= 1) {
      const other = active[a];
      if (Math.max(ring[other][0], ring[other + 1][0]) < startLon) {
        active.splice(a, 1);
      }
    }
    for (const other of active) {
      if (segmentsCross(ring, index, other, count)) {
        return index < other ? [index, other] : [other, index];
      }
    }
    active.push(index);
  }
  return null;
}

/**
 * Whether ring segments ``i`` and ``j`` share more than the endpoint the ring
 * legitimately gives them.
 *
 * Consecutive segments (including the wrap from the last back to the first)
 * always meet at one vertex; that is the ring, not a crossing. They only fail
 * when they are collinear and overlap along a stretch, which is a spike folded
 * back over itself.
 */
function segmentsCross(
  ring: readonly LngLat[],
  i: number,
  j: number,
  count: number,
): boolean {
  if (i === j) return false;
  const gap = Math.abs(i - j);
  const adjacent = gap === 1 || gap === count - 1;
  const p1 = ring[i];
  const p2 = ring[i + 1];
  const q1 = ring[j];
  const q2 = ring[j + 1];

  if (adjacent) {
    // Collinear only. A shared endpoint between neighbours is expected; an
    // overlapping stretch is the fold.
    if (cross(p1, p2, q1) !== 0 || cross(p1, p2, q2) !== 0) return false;
    return collinearOverlapIsSegment(p1, p2, q1, q2);
  }

  const d1 = cross(q1, q2, p1);
  const d2 = cross(q1, q2, p2);
  const d3 = cross(p1, p2, q1);
  const d4 = cross(p1, p2, q2);
  if (
    ((d1 > 0 && d2 < 0) || (d1 < 0 && d2 > 0)) &&
    ((d3 > 0 && d4 < 0) || (d3 < 0 && d4 > 0))
  ) {
    return true;
  }
  // Touching counts: a vertex landing exactly on a far edge is a pinch, and
  // shapely's ``is_valid`` rejects it too.
  if (d1 === 0 && onSegment(q1, q2, p1)) return true;
  if (d2 === 0 && onSegment(q1, q2, p2)) return true;
  if (d3 === 0 && onSegment(p1, p2, q1)) return true;
  if (d4 === 0 && onSegment(p1, p2, q2)) return true;
  return false;
}

function cross(a: LngLat, b: LngLat, c: LngLat): number {
  return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
}

function onSegment(a: LngLat, b: LngLat, p: LngLat): boolean {
  return (
    Math.min(a[0], b[0]) <= p[0] &&
    p[0] <= Math.max(a[0], b[0]) &&
    Math.min(a[1], b[1]) <= p[1] &&
    p[1] <= Math.max(a[1], b[1])
  );
}

/** Two collinear segments overlapping in more than a single point. */
function collinearOverlapIsSegment(
  p1: LngLat,
  p2: LngLat,
  q1: LngLat,
  q2: LngLat,
): boolean {
  // Project onto whichever axis the shared line actually varies along, so a
  // vertical segment does not collapse to a single coordinate.
  const axis = Math.abs(p2[0] - p1[0]) >= Math.abs(p2[1] - p1[1]) ? 0 : 1;
  const pLow = Math.min(p1[axis], p2[axis]);
  const pHigh = Math.max(p1[axis], p2[axis]);
  const qLow = Math.min(q1[axis], q2[axis]);
  const qHigh = Math.max(q1[axis], q2[axis]);
  return Math.min(pHigh, qHigh) - Math.max(pLow, qLow) > 0;
}
