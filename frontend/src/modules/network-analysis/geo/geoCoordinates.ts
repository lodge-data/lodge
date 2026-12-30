/**
 * Reconstructing full-precision lon/lat from the packed geographic artifact.
 *
 * The server packs each coordinate as a float32 high part plus a float32 low
 * part carrying the residue, NOT as an offset from a per-artifact origin.
 * deck.gl's ``LNGLAT_OFFSETS`` mode linearizes the Mercator scale about its
 * origin latitude, which is off by roughly 1.6 km at 5 degrees from the origin
 * and 97 km at 20 degrees: a CONUS-wide artifact would draw northern
 * facilities a hundred kilometres from where they are. So there is no origin
 * to consume here, and a header carrying ``origin_lon``/``origin_lat`` would
 * be a different (rejected) format.
 *
 * Adding the two parts back together recovers the double to within about
 * 1.5e-14 degrees. Handing deck.gl the resulting ``Float64Array`` is what
 * keeps that precision on the GPU: ``DataColumn`` sees a float64 binary value
 * on an ``fp64`` attribute and splits it into the ``instancePositions`` /
 * ``instancePositions64Low`` pair itself. Passing a ``Float32Array`` instead
 * would silently quantize longitudes to about 0.85 m near the meridian and
 * 1.7 m past 128 degrees, which is the whole margin of a facility-level map.
 */

import { WebMercatorViewport } from "@deck.gl/core";
import { writeGeoElevations } from "./geoElevation";
import type { PackedNetworkBinaryGraph } from "../network-binary-format";

/** Lon/lat/altitude triples for every node, at full float64 precision. */
export function geoNodePositions(
  graph: PackedNetworkBinaryGraph,
  nodeElevations: Float32Array = graph.arrays.nodeZ,
): Float64Array {
  const { nodeX, nodeY, nodeXLow, nodeYLow } = graph.arrays;
  const count = graph.nodeCount;
  const positions = new Float64Array(count * 3);
  for (let index = 0; index < count; index += 1) {
    const offset = index * 3;
    positions[offset] = (nodeX[index] ?? 0) + (nodeXLow[index] ?? 0);
    positions[offset + 1] = (nodeY[index] ?? 0) + (nodeYLow[index] ?? 0);
    positions[offset + 2] = 0;
  }
  // Absolute ground elevation, written by the module that also owns what an
  // unknown one means. Road and region geometry
  // use their own exact-ground buffers; this buffer exists only for entities.
  writeGeoElevations(positions, nodeElevations, count);
  return positions;
}

/** One node's reconstructed longitude and latitude. */
export function geoNodeLngLat(
  graph: PackedNetworkBinaryGraph,
  index: number,
): [number, number] {
  const { nodeX, nodeY, nodeXLow, nodeYLow } = graph.arrays;
  return [
    (nodeX[index] ?? 0) + (nodeXLow[index] ?? 0),
    (nodeY[index] ?? 0) + (nodeYLow[index] ?? 0),
  ];
}

export interface GeoViewportBounds {
  minLon: number;
  minLat: number;
  maxLon: number;
  maxLat: number;
}

export const LON_LIMIT = 180;
export const LAT_LIMIT = 90;

/** Wrap a longitude into [-180, 180]. A camera panned past the antimeridian
 *  reports unwrapped values (170 through 190) and those are ordinary pans,
 *  not errors. */
export function wrapLongitude(value: number): number {
  const wrapped = (((value + LON_LIMIT) % 360) + 360) % 360;
  return wrapped - LON_LIMIT;
}

export function clampLatitude(value: number): number {
  return Math.min(LAT_LIMIT, Math.max(-LAT_LIMIT, value));
}

/**
 * The ground a PITCHED camera can see, measured from deck's own projection.
 *
 * ``WebMercatorViewport.getBounds()`` unprojects the frame's corners onto the
 * ground plane, so it accounts for pitch and bearing together -- which matters,
 * because a rotated camera's trapezoid is not axis-aligned and its bounding box
 * is wider than either span alone.
 *
 * Returns null when the projection cannot answer. At extreme pitch the top of
 * the frame approaches the horizon, where the unprojected corner runs to
 * infinity; the caller falls back to the flat box, which is too small but
 * finite, rather than requesting a non-finite one.
 */
function pitchedViewportBounds(
  view: {
    longitude: number;
    latitude: number;
    zoom: number;
    pitch: number;
    bearing: number;
  },
  size: { width: number; height: number },
): GeoViewportBounds | null {
  let west: number;
  let south: number;
  let east: number;
  let north: number;
  try {
    // ``[west, south, east, north]`` -- deck returns the flat form here.
    [west, south, east, north] = new WebMercatorViewport({
      longitude: view.longitude,
      latitude: view.latitude,
      zoom: view.zoom,
      pitch: view.pitch,
      bearing: view.bearing,
      width: size.width,
      height: size.height,
    }).getBounds();
  } catch {
    return null;
  }
  if (
    !Number.isFinite(west) ||
    !Number.isFinite(south) ||
    !Number.isFinite(east) ||
    !Number.isFinite(north)
  ) {
    return null;
  }
  // Past a full turn of longitude the camera is looking at every meridian, and
  // the box has to say so rather than wrap into a sliver -- the same rule the
  // flat path states at length.
  const wraps = east - west >= 360;
  return {
    minLon: wraps ? -LON_LIMIT : wrapLongitude(west),
    maxLon: wraps ? LON_LIMIT : wrapLongitude(east),
    minLat: clampLatitude(south),
    maxLat: clampLatitude(north),
  };
}

/**
 * The box a Web Mercator camera is looking at.
 *
 * Lives with the other coordinate maths rather than on the canvas because the
 * canvas is no longer its only caller: the basemap's graticule, the pane's
 * window requests and the cluster query all have to agree on what "in view"
 * means, and three restatements of the same 360-degrees-over-512-pixels
 * arithmetic is three chances for them to disagree about the edge of the map.
 */
export function viewportBounds(
  view: {
    longitude: number;
    latitude: number;
    zoom: number;
    pitch?: number;
    bearing?: number;
  },
  size: { width: number; height: number },
): GeoViewportBounds {
  // A TILTED camera sees far past the box a flat one covers. Overhead, the
  // frame is ``height`` pixels of ground; pitched, the top of it runs away
  // toward the horizon, so the ground actually on screen is a trapezoid that
  // can be several times deeper than the flat box.
  //
  // Getting this wrong is invisible in the chrome and glaring on the map. The
  // pane requests the flat box, the far half of the frame is ground nobody
  // asked the server about, and every facility up there is simply missing --
  // while the window truthfully reports that it returned everything in the box
  // it was given. Nothing is in a position to notice.
  //
  // Deck's own projection decides which pixels show which ground, so the box
  // is measured FROM it rather than re-derived here. It is the same viewport
  // class the label declutter projects through, which is what keeps "what we
  // fetch" and "what we can see" one answer instead of two that drift.
  const pitch = view.pitch ?? 0;
  const bearing = view.bearing ?? 0;
  if ((pitch !== 0 || bearing !== 0) && size.width > 0 && size.height > 0) {
    const pitched = pitchedViewportBounds({ ...view, pitch, bearing }, size);
    if (pitched) return pitched;
  }
  const scale = WORLD_SIZE_AT_ZOOM_0 * 2 ** view.zoom;
  const lonSpan = (size.width / scale) * 360;
  const latSpan = (size.height / scale) * 180;
  // A viewport at least as wide as the planet is looking at all of it, and it
  // has to say so. Wrapping the two edges instead produces a box whose west
  // edge is EAST of its east edge by a hair -- or, at exactly 360 degrees, the
  // same meridian twice -- which every consumer then reads as an antimeridian
  // crossing and resolves to a sliver. A zoomed-all-the-way-out map would ask
  // for, and cluster, almost nothing.
  const wraps = lonSpan >= 360;
  return {
    minLon: wraps ? -LON_LIMIT : wrapLongitude(view.longitude - lonSpan / 2),
    maxLon: wraps ? LON_LIMIT : wrapLongitude(view.longitude + lonSpan / 2),
    minLat: clampLatitude(view.latitude - latSpan / 2),
    maxLat: clampLatitude(view.latitude + latSpan / 2),
  };
}

/**
 * ``bounds`` snapped OUTWARD onto a grid whose cell shrinks with the zoom.
 *
 * For consumers that re-derive an expensive answer from the visible box and
 * whose answer does not actually change under a small pan -- the cluster
 * query, whose bubbles are the same bubbles until the box crosses one of them.
 * Given the raw box, every frame of a drag produces a new box, a new query and
 * a new result object, and the result object is what rebuilds the label
 * candidates, the declutter pass and every cluster layer downstream.
 *
 * Snapped, a pan inside one cell asks the identical question, so the caller's
 * memo can be keyed on these four numbers and return the same object. The cost
 * is a box up to one cell larger on each side: the query answers with clusters
 * just off screen, which the viewport clips.
 *
 * The cell is an eighth of a typical viewport at any zoom, so the tolerance
 * scales the way the map does -- a fixed number of degrees would be the whole
 * world at zoom 0 and imperceptible at zoom 18.
 *
 * The longitudes are left ALONE for a box that crosses the antimeridian --
 * where ``minLon`` is east of ``maxLon``, the shape ``wrapLongitude`` produces
 * for a camera sitting on it. Snapping the two edges independently there does
 * not widen that box, it rewrites which side of the seam each edge is on, and
 * the consumer answers for two wedges that are not the ones on screen. That
 * cost most of a world map's clusters. Latitude never wraps, so it is always
 * snapped; the stability this buys is an optimization, and an optimization
 * that changes the answer is not one.
 */
export function snapGeoBounds(
  bounds: GeoViewportBounds,
  zoom: number,
): GeoViewportBounds {
  const cell = 360 / 2 ** (Math.max(0, zoom) + 2);
  const snapDown = (value: number) => Math.floor(value / cell) * cell;
  const snapUp = (value: number) => Math.ceil(value / cell) * cell;
  const wraps = bounds.minLon > bounds.maxLon;
  return {
    minLon: wraps
      ? bounds.minLon
      : Math.max(-LON_LIMIT, snapDown(bounds.minLon)),
    maxLon: wraps ? bounds.maxLon : Math.min(LON_LIMIT, snapUp(bounds.maxLon)),
    minLat: clampLatitude(snapDown(bounds.minLat)),
    maxLat: clampLatitude(snapUp(bounds.maxLat)),
  };
}

/**
 * The latitude Web Mercator stops at.
 *
 * Distinct from ``LAT_LIMIT``, which is the limit of a coordinate being a
 * coordinate at all. This one is a property of the projection: the y term
 * diverges at the pole, so every consumer has to stop somewhere, and they all
 * have to stop at the SAME place or a tile and the label drawn over it
 * disagree about where the pole is.
 */
export const MERCATOR_MAX_LATITUDE = 85.051129;

/** Web Mercator world width in CSS pixels at zoom 0. */
export const WORLD_SIZE_AT_ZOOM_0 = 512;

/** World size in CSS pixels at a fractional zoom. */
export function mercatorWorldSize(zoom: number): number {
  return WORLD_SIZE_AT_ZOOM_0 * 2 ** zoom;
}

/**
 * Project a longitude/latitude to Web Mercator, scaled by ``scale``.
 *
 * ``scale`` is whatever unit the caller counts the world in: ``2 ** level``
 * for tiles, ``mercatorWorldSize(zoom)`` for CSS pixels. y is down, matching
 * both the slippy tile scheme and screen space.
 *
 * One implementation on purpose. This projection was written out twice in two
 * different but algebraically identical spellings of the y term, so a
 * correction to one would silently not reach the other.
 *
 * Label placement no longer reads it: a pitched camera makes screen overlap a
 * function of the whole view rather than of zoom alone, so the labels project
 * through deck's own viewport (see ``geo/geoLabelDeclutter``). This is now the
 * tile addressing's projection, and ``mercatorWorldSize`` below serves the
 * label pass's camera QUANTIZATION rather than its placement.
 */
export function lngLatToMercator(
  longitude: number,
  latitude: number,
  scale: number,
): [number, number] {
  const clamped = Math.min(
    MERCATOR_MAX_LATITUDE,
    Math.max(-MERCATOR_MAX_LATITUDE, latitude),
  );
  const radians = (clamped * Math.PI) / 180;
  return [
    ((longitude + 180) / 360) * scale,
    ((1 - Math.asinh(Math.tan(radians)) / Math.PI) / 2) * scale,
  ];
}

/**
 * Whether a position is a coordinate at all.
 *
 * The one range predicate for the whole geographic pane. It was written out
 * four times over -- ring decoding, ring validation, footprint parsing, the
 * drawing pointer -- and four copies of a bounds test is four chances for one
 * of them to admit a latitude of 91 and put a facility off the top of the
 * world.
 */
export function isLngLatInRange(lon: number, lat: number): boolean {
  return (
    Number.isFinite(lon) &&
    Number.isFinite(lat) &&
    lon >= -LON_LIMIT &&
    lon <= LON_LIMIT &&
    lat >= -LAT_LIMIT &&
    lat <= LAT_LIMIT
  );
}

/** True when the ring's last position repeats its first. */
export function ringIsClosed(ring: readonly [number, number][]): boolean {
  if (ring.length < 2) return false;
  const first = ring[0];
  const last = ring[ring.length - 1];
  return first[0] === last[0] && first[1] === last[1];
}

/** The ring with its first position repeated at the end, if it is not there
 *  already. Both the drawn regions and the parsed footprints need it, and a
 *  ring closed by one rule and not the other is a polygon that renders in one
 *  place and validates in another. */
export function closeRing(
  ring: readonly [number, number][],
): [number, number][] {
  const copy = ring.map((position): [number, number] => [
    position[0],
    position[1],
  ]);
  if (copy.length === 0 || ringIsClosed(copy)) return copy;
  copy.push([copy[0][0], copy[0][1]]);
  return copy;
}

/**
 * Bounds that fit every placed node, for the initial camera. Returns null for
 * an empty node set rather than a world box: "fit to nothing" and "fit to the
 * whole planet" are different states and the caller shows different chrome.
 *
 * Longitudes are accumulated unwrapped around the first node so a cluster
 * straddling the antimeridian fits to the cluster rather than to the 350
 * degrees of empty ocean on the other side of it.
 */
export function geoNodeBounds(
  graph: PackedNetworkBinaryGraph,
): GeoViewportBounds | null {
  const count = graph.nodeCount;
  if (count === 0) return null;
  const [anchorLon, anchorLat] = geoNodeLngLat(graph, 0);
  let minLon = anchorLon;
  let maxLon = anchorLon;
  let minLat = anchorLat;
  let maxLat = anchorLat;
  for (let index = 1; index < count; index += 1) {
    const [lon, lat] = geoNodeLngLat(graph, index);
    // Measure each node the short way round from the anchor.
    const unwrapped = anchorLon + wrapLongitude(lon - anchorLon);
    minLon = Math.min(minLon, unwrapped);
    maxLon = Math.max(maxLon, unwrapped);
    minLat = Math.min(minLat, lat);
    maxLat = Math.max(maxLat, lat);
  }
  return {
    minLon,
    minLat: clampLatitude(minLat),
    maxLon,
    maxLat: clampLatitude(maxLat),
  };
}

/** A latitude's height on the projected map, in degrees of longitude. */
function mercatorY(latitude: number): number {
  const radians = (clampLatitude(latitude) * Math.PI) / 180;
  return (Math.log(Math.tan(Math.PI / 4 + radians / 2)) * 180) / Math.PI;
}

function mercatorLatitude(y: number): number {
  const radians = (y * Math.PI) / 180;
  return ((2 * Math.atan(Math.exp(radians)) - Math.PI / 2) * 180) / Math.PI;
}

/** Camera that frames ``bounds`` in a viewport of the given pixel size.
 *  A degenerate box (one node, or a cluster inside a building) would ask for
 *  an infinite zoom, so the span has a floor of 1e-4 degrees, matching
 *  GEO_BBOX_QUANTUM_DEGREES -- the FLOOR of the server's bbox cache grid. The
 *  grid itself scales with the viewport; this only has to agree with its
 *  tightest cell. */
export function geoFitViewState(
  bounds: GeoViewportBounds,
  size: { width: number; height: number },
  options: { maxZoom?: number; paddingPx?: number } = {},
): { longitude: number; latitude: number; zoom: number } {
  const maxZoom = options.maxZoom ?? 16;
  const padding = options.paddingPx ?? 48;
  const width = Math.max(1, size.width - padding * 2);
  const height = Math.max(1, size.height - padding * 2);
  const lonSpan = Math.max(bounds.maxLon - bounds.minLon, 1e-4);
  // Web Mercator: 360 degrees of longitude spans 512 CSS pixels at zoom 0, and
  // a latitude is stretched the further it is from the equator, so height is
  // measured, and centred, on the projected map.
  const bottom = mercatorY(bounds.minLat);
  const top = mercatorY(bounds.maxLat);
  const latSpan = Math.max(top - bottom, 1e-4);
  const zoomX = Math.log2((width * 360) / (512 * lonSpan));
  const zoomY = Math.log2((height * 360) / (512 * latSpan));
  const zoom = Math.min(maxZoom, Math.max(0, Math.min(zoomX, zoomY)));
  return {
    longitude: wrapLongitude((bounds.minLon + bounds.maxLon) / 2),
    latitude: clampLatitude(mercatorLatitude((bottom + top) / 2)),
    zoom,
  };
}

/** Coordinate key at ~1 metre: geocoded stacks are exactly equal, and a
 *  coarser key would weld distinct nearby places together. */
export function positionKey(lon: number, lat: number): string {
  return `${lon.toFixed(5)},${lat.toFixed(5)}`;
}

/** Coordinate key at ~100 m. Two geocodes of one town differ in their trailing
 *  decimals, and a person whose replay position is a block from their placed
 *  dot is at their placed dot for every purpose but surveying. */
export function nearbyPositionKey(lon: number, lat: number): string {
  return `${lon.toFixed(3)},${lat.toFixed(3)}`;
}
