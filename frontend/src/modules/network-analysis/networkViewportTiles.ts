import { serializePropertyFilterParams } from "@/lib/propertyFilterParams";
import { LAT_LIMIT, LON_LIMIT, wrapLongitude } from "./geo/geoCoordinates";
import {
  quantizeProjectionTile,
  VIEWPORT_TILE_MIN_SPAN,
  type ViewportBounds,
} from "@lodge-labs/gpu-graph";
import type { NetworkFilters } from "./types";

/** Every longitude and latitude there is.
 *
 *  What a project small enough to ship whole asks for, so that every camera
 *  quantizes to ONE tile key and no pan or zoom can produce a second request.
 *  Emitted closed rather than wrapped, for the reason
 *  ``quantizeGeographicTile`` gives: wrapped edges collapse to a zero-width
 *  box at exactly the extent that is meant to contain everything. */
export const GEO_WORLD_BOUNDS: ViewportBounds = {
  minX: -LON_LIMIT,
  minY: -LAT_LIMIT,
  maxX: LON_LIMIT,
  maxY: LAT_LIMIT,
};

/**
 * A tile must never collapse to a point, so the span has a floor. In
 * projection units 1 is a sensible floor. In degrees it is catastrophic: 1
 * degree is ~110 km, and a city-level viewport is ~0.05 degrees, so every
 * zoomed-in geographic request would widen to a metro-sized box and spend the
 * whole node budget on the wrong scale. The geographic floor is 1e-4 degrees
 * (~11 m), which matches the server's bbox cache quantum so a quantized tile
 * lands exactly on a cache key.
 */
const TILE_MIN_SPAN = {
  projection: VIEWPORT_TILE_MIN_SPAN,
  lnglat: 1e-4,
} as const;

/**
 * Geographic tiles are grown less aggressively than relational ones. The
 * relational scale exists to absorb pans across a force layout, where nodes
 * are spread evenly; geographic density is metro-clustered, so an oversized
 * box wastes the budget on one city instead of covering the pan.
 */
const GEO_TILE_SCALE = 1.4;

export type ViewportTileSpace = keyof typeof TILE_MIN_SPAN;

function quantizeGeographicTile(bounds: ViewportBounds): ViewportBounds {
  // A viewport straddling the antimeridian arrives with minX > maxX. Measure
  // its width the long way round rather than treating it as a box spanning
  // almost the whole planet.
  const rawWidth =
    bounds.maxX >= bounds.minX
      ? bounds.maxX - bounds.minX
      : bounds.maxX + 360 - bounds.minX;
  const width = Math.max(rawWidth, TILE_MIN_SPAN.lnglat);
  const height = Math.max(bounds.maxY - bounds.minY, TILE_MIN_SPAN.lnglat);
  const tileWidth = Math.min(width * GEO_TILE_SCALE, 360);
  const tileHeight = height * GEO_TILE_SCALE;
  const stepX = tileWidth / 3;
  const stepY = tileHeight / 3;
  const centerX = wrapLongitude(bounds.minX + rawWidth / 2);
  const centerY = (bounds.minY + bounds.maxY) / 2;
  const snappedCenterX = Math.round(centerX / stepX) * stepX;
  const snappedCenterY = Math.round(centerY / stepY) * stepY;
  // Latitudes clamp. Growing a polar viewport past the pole would otherwise
  // ask the server for latitudes that cannot exist.
  const minY = Math.max(snappedCenterY - tileHeight / 2, -LAT_LIMIT);
  const maxY = Math.min(snappedCenterY + tileHeight / 2, LAT_LIMIT);
  if (tileWidth >= 360) {
    // A tile covering every longitude is emitted as the closed world box.
    // Wrapping its edges gives minX === maxX === -180, which reads as a
    // zero-width box rather than as the whole planet: the pane would come up
    // empty at exactly the zoom that is supposed to show everything.
    return { minX: -LON_LIMIT, minY, maxX: LON_LIMIT, maxY };
  }
  return {
    // Longitudes wrap: a tile grown across the antimeridian arrives at the
    // server as minX > maxX, which is how it names the crossing.
    minX: wrapLongitude(snappedCenterX - tileWidth / 2),
    maxX: wrapLongitude(snappedCenterX + tileWidth / 2),
    minY,
    maxY,
  };
}

export function quantizeViewportTile(
  bounds: ViewportBounds,
  space: ViewportTileSpace = "projection",
): ViewportBounds {
  if (space === "lnglat") return quantizeGeographicTile(bounds);
  return quantizeProjectionTile(bounds);
}

/**
 * Two decimals is ~1.1 km in degrees, which collides genuinely different
 * facility-level viewports onto one cache entry, so geographic keys keep six.
 */
function roundedTileCoord(value: number, space: ViewportTileSpace): string {
  return value.toFixed(space === "lnglat" ? 6 : 2);
}

export function viewportTileKey(
  projectId: string,
  filters: NetworkFilters,
  tile: ViewportBounds,
  space: ViewportTileSpace = "projection",
): string {
  return [
    projectId,
    space,
    filters.layer ?? "world",
    filters.min_mention_count,
    filters.center_entity_ids.join(","),
    filters.center_entity_ids.length > 0 ? String(filters.hops) : "",
    filters.entity_types.join(","),
    filters.relationship_types.join(","),
    serializePropertyFilterParams(filters.property_filters).join(","),
    roundedTileCoord(tile.minX, space),
    roundedTileCoord(tile.minY, space),
    roundedTileCoord(tile.maxX, space),
    roundedTileCoord(tile.maxY, space),
  ].join("|");
}
