/**
 * Drawn zones: the reusable regions an analyst traces on a geographic pane.
 *
 * Every mutation the drawing UI performs is a pure function here, so the
 * bounds are enforced in one place and the reducer in ``useGeoDrawing`` stays
 * a thin dispatcher over tested transitions.
 *
 * ``MAX_DRAWN_ZONES`` and ``MAX_ZONE_VERTICES`` bound the list because every
 * filtering zone is a region-select request body: an unbounded list of traced
 * coastlines is an unbounded request, and the pane holds all of them in memory
 * for the life of the session.
 */

import { closeRing, openRing, validateRing } from "./ring";
import { formatNumber } from "@/lib/format";
import type { DrawnPolygon, GeoRegionTone, LngLat } from "./types";
import type { LocalizedText } from "@/lib/i18n";

/** How many regions one pane may keep. */
export const MAX_DRAWN_ZONES = 24;

/**
 * Per-zone vertex ceiling. Deliberately far below the server's 20,000-vertex
 * request cap: a pane holds up to ``MAX_DRAWN_ZONES`` of these at once, so the
 * product of the two is the number that matters.
 */
export const MAX_ZONE_VERTICES = 2_000;

/** Longest zone name kept. Names are operator labels, not documents. */
const MAX_ZONE_NAME = 120;

export interface ZoneMutation {
  zones: DrawnPolygon[];
  /** Operator-facing reason the mutation was refused. ``null`` on success. */
  error: LocalizedText | null;
}

function ok(zones: DrawnPolygon[]): ZoneMutation {
  return { zones, error: null };
}

function refuse(zones: DrawnPolygon[], error: LocalizedText): ZoneMutation {
  return { zones, error };
}

/** Sequentially numbered default label that does not collide with existing ones. */
export function nextZoneName(zones: readonly DrawnPolygon[]): string {
  const taken = new Set(zones.map((zone) => zone.name));
  for (let n = zones.length + 1; ; n += 1) {
    const candidate = `Region ${n}`;
    if (!taken.has(candidate)) return candidate;
  }
}

function newZoneId(): string {
  const globalCrypto = globalThis.crypto;
  if (globalCrypto && typeof globalCrypto.randomUUID === "function") {
    return globalCrypto.randomUUID();
  }
  return `zone-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function zoneRing(zone: DrawnPolygon): LngLat[] {
  return zone.geometry.coordinates[0] ?? [];
}

function withRing(zone: DrawnPolygon, ring: LngLat[]): DrawnPolygon {
  return { ...zone, geometry: { type: "Polygon", coordinates: [ring] } };
}

/**
 * Close a draft vertex list into a zone, or refuse with the reason.
 *
 * This is where the client-side topology guard actually bites: the ring is
 * validated BEFORE it becomes a zone, so a self-intersecting outline never
 * reaches the persisted list and never reaches region select.
 */
export function commitDraft(
  zones: readonly DrawnPolygon[],
  draft: readonly LngLat[],
  options: { name?: string } = {},
): ZoneMutation {
  const list = [...zones];
  if (list.length >= MAX_DRAWN_ZONES) {
    return refuse(
      list,
      `This pane already holds ${MAX_DRAWN_ZONES} regions. Delete one to draw another.`,
    );
  }
  if (draft.length > MAX_ZONE_VERTICES) {
    return refuse(
      list,
      `A saved region is limited to ${formatNumber(MAX_ZONE_VERTICES)} points.`,
    );
  }
  const ring = closeRing(draft);
  const validation = validateRing(ring);
  if (!validation.ok) return refuse(list, validation.message);
  list.push({
    id: newZoneId(),
    name: (options.name ?? nextZoneName(zones)).slice(0, MAX_ZONE_NAME),
    geometry: { type: "Polygon", coordinates: [ring] },
    use_as_filter: true,
  });
  return ok(list);
}

/** Move one vertex of one zone, refusing the move that would cross the ring. */
export function moveZoneVertex(
  zones: readonly DrawnPolygon[],
  polygonId: string,
  index: number,
  position: LngLat,
): ZoneMutation {
  const list = [...zones];
  const at = list.findIndex((zone) => zone.id === polygonId);
  if (at < 0) return refuse(list, "That region no longer exists.");
  const open = openRing(zoneRing(list[at]));
  if (index < 0 || index >= open.length) {
    return refuse(list, "That corner no longer exists.");
  }
  open[index] = [position[0], position[1]];
  const ring = closeRing(open);
  const validation = validateRing(ring);
  if (!validation.ok) return refuse(list, validation.message);
  list[at] = withRing(list[at], ring);
  return ok(list);
}

/** Remove one vertex, refusing below three corners or when the result crosses. */
export function deleteZoneVertex(
  zones: readonly DrawnPolygon[],
  polygonId: string,
  index: number,
): ZoneMutation {
  const list = [...zones];
  const at = list.findIndex((zone) => zone.id === polygonId);
  if (at < 0) return refuse(list, "That region no longer exists.");
  const open = openRing(zoneRing(list[at]));
  if (index < 0 || index >= open.length) {
    return refuse(list, "That corner no longer exists.");
  }
  if (open.length <= 3) {
    return refuse(
      list,
      "A region needs at least three corners. Delete the region instead.",
    );
  }
  open.splice(index, 1);
  const ring = closeRing(open);
  const validation = validateRing(ring);
  if (!validation.ok) return refuse(list, validation.message);
  list[at] = withRing(list[at], ring);
  return ok(list);
}

export function deleteZone(
  zones: readonly DrawnPolygon[],
  polygonId: string,
): ZoneMutation {
  return ok(zones.filter((zone) => zone.id !== polygonId));
}

export function renameZone(
  zones: readonly DrawnPolygon[],
  polygonId: string,
  name: string,
): ZoneMutation {
  const trimmed = name.trim();
  if (!trimmed) return refuse([...zones], "A region needs a name.");
  return ok(
    zones.map((zone) =>
      zone.id === polygonId
        ? { ...zone, name: trimmed.slice(0, MAX_ZONE_NAME) }
        : zone,
    ),
  );
}

export function toggleZoneFilter(
  zones: readonly DrawnPolygon[],
  polygonId: string,
): ZoneMutation {
  return ok(
    zones.map((zone) =>
      zone.id === polygonId
        ? { ...zone, use_as_filter: !zone.use_as_filter }
        : zone,
    ),
  );
}

export function setZoneTone(
  zones: readonly DrawnPolygon[],
  polygonId: string,
  tone: GeoRegionTone,
): ZoneMutation {
  return ok(
    zones.map((zone) => (zone.id === polygonId ? { ...zone, tone } : zone)),
  );
}

/** The GeoJSON body for region select / spatial clip. */
export function zoneGeoJson(zone: DrawnPolygon): {
  type: "Polygon";
  coordinates: LngLat[][];
} {
  return { type: "Polygon", coordinates: [zoneRing(zone)] };
}

/** Topmost saved region containing a ground coordinate. Region fills are not
 * Deck pick targets because they must not block entities beneath them; this
 * supplies the complementary empty-ground hit test. */
export function zoneContainingPoint(
  zones: readonly DrawnPolygon[],
  point: LngLat,
): DrawnPolygon | null {
  for (let zoneIndex = zones.length - 1; zoneIndex >= 0; zoneIndex -= 1) {
    const zone = zones[zoneIndex];
    const ring = zoneRing(zone);
    if (ring.length < 4) continue;
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
      const [xi, yi] = ring[i];
      const [xj, yj] = ring[j];
      const crosses =
        yi > point[1] !== yj > point[1] &&
        point[0] < ((xj - xi) * (point[1] - yi)) / (yj - yi) + xi;
      if (crosses) inside = !inside;
    }
    if (inside) return zone;
  }
  return null;
}

export { zoneRing };
