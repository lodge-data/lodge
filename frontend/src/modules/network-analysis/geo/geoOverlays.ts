/**
 * Raster overlays: rasters drawn on the ground of the geographic pane.
 *
 * Two kinds share one catalogue. A deployment overlay (``kind: "tiles"``,
 * precipitation radar) is a tile pyramid keyed to the replay clock: the frame
 * is the newest at or before the playhead, or the newest observed frame when
 * the pane is live, and frames change by swapping the source's tiles in place.
 * A project overlay (``kind: "image"``, a modelled noise contour, a hillshade)
 * is one image laid over its bounds and shown whenever it is switched on.
 *
 * GROUND, like a zone: MapLibre raster layers, so they drape the terrain and
 * the deck.gl marks always draw above them. ``draw_order`` places each one
 * against the zones, which sit at 0: below zero paints under the zones, zero
 * and above over them, and higher is nearer the viewer within either group.
 */
import type { Map as MapLibreMap } from "maplibre-gl";
import { BASE_URL, apiFetch } from "@/api/client";
import {
  GEO_ZONE_FILL_LAYER_ID,
  GEO_ZONE_LINE_LAYER_ID,
  zoneInsertBeforeId,
} from "./geoZoneLayer";
import { geoOverlayApiPath } from "./geoMapOrigin";

export interface GeoOverlayFrame {
  time: number;
  token: string;
  nowcast: boolean;
}

export interface GeoOverlayLegendStop {
  color: string;
  label: string;
}

export interface GeoOverlayLegend {
  title?: string | null;
  stops: GeoOverlayLegendStop[];
}

interface GeoOverlayBase {
  id: string;
  provider: string;
  label: string;
  attribution: string;
  opacity: number;
  draw_order: number;
  legend?: GeoOverlayLegend | null;
}

export interface GeoTileOverlay extends GeoOverlayBase {
  kind: "tiles";
  tile_size: number;
  max_zoom: number;
  tile_template: string;
  frames: GeoOverlayFrame[];
}

export interface GeoImageOverlay extends GeoOverlayBase {
  kind: "image";
  /** API-relative path naming the exact rendition. */
  image_url: string;
  /** ``[west, south, east, north]`` in WGS84 degrees. */
  bounds: [number, number, number, number];
  entity_id?: string | null;
  updated_at?: string | null;
}

export type GeoOverlay = GeoTileOverlay | GeoImageOverlay;

export interface GeoOverlayCatalog {
  overlays: GeoOverlay[];
}

export async function fetchGeoOverlays(
  projectId: string,
  signal?: AbortSignal,
): Promise<GeoOverlay[]> {
  const body = await apiFetch<GeoOverlayCatalog | null>(
    geoOverlayApiPath(projectId),
    { signal },
  );
  return body?.overlays ?? [];
}

/**
 * The frame an overlay shows for the replay instant: the newest frame at or
 * before ``playheadEpochSeconds``, the newest observed frame when the pane
 * is live (null), and nothing when the instant predates every frame.
 */
export function selectGeoOverlayFrame(
  frames: readonly GeoOverlayFrame[],
  playheadEpochSeconds: number | null,
): GeoOverlayFrame | null {
  if (frames.length === 0) return null;
  if (playheadEpochSeconds === null) {
    const observed = frames.filter((frame) => !frame.nowcast);
    const pool = observed.length > 0 ? observed : frames;
    return pool.reduce((best, frame) => (frame.time > best.time ? frame : best));
  }
  let chosen: GeoOverlayFrame | null = null;
  for (const frame of frames) {
    if (frame.time <= playheadEpochSeconds && (!chosen || frame.time > chosen.time)) {
      chosen = frame;
    }
  }
  return chosen;
}

const OVERLAY_ID_PREFIX = "lodge-geo-overlay-";
const OVERLAY_LAYER_SUFFIX = "-raster";

export function geoOverlaySourceId(overlayId: string): string {
  return `${OVERLAY_ID_PREFIX}${overlayId}`;
}

export function geoOverlayLayerId(overlayId: string): string {
  return `${OVERLAY_ID_PREFIX}${overlayId}${OVERLAY_LAYER_SUFFIX}`;
}

function isOverlayLayerId(layerId: string): boolean {
  return layerId.startsWith(OVERLAY_ID_PREFIX) && layerId.endsWith(OVERLAY_LAYER_SUFFIX);
}

/** An overlay path from the catalogue, joined onto the overlay prefix of the
 *  project this pane reads under: the prefix the request guard admits. The
 *  client prefixes the API base it reaches the API at, as the basemap does. */
function overlayUrl(projectId: string, relativePath: string): string {
  return `${BASE_URL}${geoOverlayApiPath(projectId)}/${relativePath}`;
}

/** The one tile URL a frame resolves to, for the source's ``tiles``. */
export function geoOverlayTileUrl(
  projectId: string,
  overlay: GeoTileOverlay,
  frame: GeoOverlayFrame,
): string {
  return overlayUrl(
    projectId,
    overlay.tile_template.replace("{token}", encodeURIComponent(frame.token)),
  );
}

export function geoOverlayImageUrl(projectId: string, overlay: GeoImageOverlay): string {
  return overlayUrl(projectId, overlay.image_url);
}

type Corners = [[number, number], [number, number], [number, number], [number, number]];

/** MapLibre's image corners: top-left, top-right, bottom-right, bottom-left. */
export function geoOverlayCorners([west, south, east, north]: GeoImageOverlay["bounds"]): Corners {
  return [
    [west, north],
    [east, north],
    [east, south],
    [west, south],
  ];
}

/** Draw order first, then id, so equal orders stack the same way every time. */
export function compareOverlayPaintOrder(left: GeoOverlay, right: GeoOverlay): number {
  return left.draw_order - right.draw_order || left.id.localeCompare(right.id);
}

/**
 * The overlays a viewer can see in the map key: every project overlay (a
 * modelled contour, a hillshade, a flood grid, published for this project),
 * and a deployment overlay only while it is on, because the radar every
 * deployment offers would otherwise put a row on every map in the product.
 * Without a way to switch overlays the key lists only the ones that are on.
 */
export function keyedGeoOverlays(
  catalogue: readonly GeoOverlay[],
  active: readonly string[],
  toggleable: boolean,
): GeoOverlay[] {
  return catalogue
    .filter(
      (overlay) =>
        active.includes(overlay.id) || (toggleable && overlay.kind === "image"),
    )
    .sort((left, right) => compareOverlayPaintOrder(right, left));
}

/**
 * Where the group UNDER the zones goes: immediately beneath the zone fill,
 * or, before any zone is drawn, where the zone layer will insert itself, so
 * zones added later still land on top.
 */
function belowZonesAnchor(map: MapLibreMap): string | undefined {
  return map.getLayer(GEO_ZONE_FILL_LAYER_ID) ? GEO_ZONE_FILL_LAYER_ID : zoneInsertBeforeId(map);
}

/**
 * Where the group OVER the zones goes.
 *
 * WEATHER GOES OVER THE SHAPES, not under them. Radar used to sit beneath
 * every zone; a deployment that fills 200-odd countries by a score then had
 * precipitation painted over by a continent of translucent colour, and the
 * operator saw no weather. An overlay is an observation of the world, while a
 * zone is a statement about it, and the observation must stay readable unless
 * the overlay itself asks to go under (a negative ``draw_order``).
 *
 * Still UNDER the first label above the zones, so place names stay legible.
 */
function aboveZonesAnchor(map: MapLibreMap, order: readonly string[]): string | undefined {
  const zoneIndex = Math.max(
    order.indexOf(GEO_ZONE_LINE_LAYER_ID),
    order.indexOf(GEO_ZONE_FILL_LAYER_ID),
  );
  return order.find((id, index) => index > zoneIndex && map.getLayer(id)?.type === "symbol");
}

function groupAnchor(map: MapLibreMap, drawOrder: number): string | undefined {
  return drawOrder < 0 ? belowZonesAnchor(map) : aboveZonesAnchor(map, map.getLayersOrder());
}

/** Stack ``layerIds`` (lowest first) directly beneath ``anchor`` (the top
 *  when undefined), moving layers only when they are not already there. */
function stackBeneath(map: MapLibreMap, layerIds: readonly string[], anchor: string | undefined): void {
  if (layerIds.length === 0) return;
  const order = map.getLayersOrder();
  const anchorIndex = anchor === undefined ? order.length : order.indexOf(anchor);
  const current = order.slice(Math.max(0, anchorIndex - layerIds.length), anchorIndex);
  if (current.length === layerIds.length && current.every((id, index) => id === layerIds[index])) {
    return;
  }
  for (const layerId of layerIds) map.moveLayer(layerId, anchor);
}

interface WantedOverlay {
  overlay: GeoOverlay;
  /** The tile URL or image URL the source should hold now. */
  url: string;
}

function wantedOverlays(
  projectId: string,
  catalogue: readonly GeoOverlay[],
  active: readonly string[],
  playheadEpochSeconds: number | null,
): WantedOverlay[] {
  const wanted: WantedOverlay[] = [];
  for (const overlay of catalogue) {
    if (!active.includes(overlay.id)) continue;
    if (overlay.kind === "image") {
      wanted.push({ overlay, url: geoOverlayImageUrl(projectId, overlay) });
      continue;
    }
    const frame = selectGeoOverlayFrame(overlay.frames, playheadEpochSeconds);
    if (frame) wanted.push({ overlay, url: geoOverlayTileUrl(projectId, overlay, frame) });
  }
  return wanted.sort((left, right) => compareOverlayPaintOrder(left.overlay, right.overlay));
}

type OverlaySource = {
  type?: string;
  tiles?: string[];
  url?: string;
  coordinates?: Corners;
  setTiles?: (tiles: string[]) => unknown;
  updateImage?: (options: { url: string; coordinates: Corners }) => unknown;
};

function removeOverlay(map: MapLibreMap, overlayId: string): void {
  // Layer before source: MapLibre refuses to drop a source a layer still
  // references, and throws rather than warns.
  const layerId = geoOverlayLayerId(overlayId);
  if (map.getLayer(layerId)) map.removeLayer(layerId);
  if (map.getSource(geoOverlaySourceId(overlayId))) map.removeSource(geoOverlaySourceId(overlayId));
}

/** Update the source in place; false when it must be rebuilt (kind changed). */
function refreshSource(source: OverlaySource, { overlay, url }: WantedOverlay): boolean {
  if (overlay.kind === "image") {
    if (source.type !== "image") return false;
    const coordinates = geoOverlayCorners(overlay.bounds);
    const moved = coordinates.some(
      ([lng, lat], index) =>
        source.coordinates?.[index]?.[0] !== lng || source.coordinates?.[index]?.[1] !== lat,
    );
    if (source.url !== url || moved) source.updateImage?.({ url, coordinates });
    return true;
  }
  if (source.type !== "raster") return false;
  if (source.tiles?.[0] !== url) source.setTiles?.([url]);
  return true;
}

function addOverlay(map: MapLibreMap, { overlay, url }: WantedOverlay): void {
  const sourceId = geoOverlaySourceId(overlay.id);
  if (overlay.kind === "image") {
    map.addSource(sourceId, {
      type: "image",
      url,
      coordinates: geoOverlayCorners(overlay.bounds),
    });
  } else {
    map.addSource(sourceId, {
      type: "raster",
      tiles: [url],
      tileSize: overlay.tile_size,
      maxzoom: overlay.max_zoom,
      attribution: overlay.attribution,
    });
  }
  map.addLayer(
    {
      id: geoOverlayLayerId(overlay.id),
      type: "raster",
      source: sourceId,
      paint: { "raster-opacity": overlay.opacity, "raster-fade-duration": 0 },
    },
    groupAnchor(map, overlay.draw_order),
  );
}

/**
 * Bring the map's overlay layers in line with what is switched on and the
 * replay instant. Overlays that are off, gone from the catalogue, or without a
 * frame for the instant come off the map; one already on the map keeps its
 * layer and has its tiles or image swapped in place, so nothing flashes. The
 * stacking is re-asserted on every call, because the zones a draw order is
 * relative to can arrive after the overlay does.
 */
export function syncGeoOverlays(
  map: MapLibreMap,
  projectId: string,
  catalogue: readonly GeoOverlay[],
  active: readonly string[],
  playheadEpochSeconds: number | null,
): void {
  if (!map.isStyleLoaded()) return;
  const wanted = wantedOverlays(projectId, catalogue, active, playheadEpochSeconds);
  const wantedLayers = new Set(wanted.map((entry) => geoOverlayLayerId(entry.overlay.id)));
  for (const layerId of map.getLayersOrder()) {
    if (!isOverlayLayerId(layerId) || wantedLayers.has(layerId)) continue;
    map.removeLayer(layerId);
    const sourceId = layerId.slice(0, -OVERLAY_LAYER_SUFFIX.length);
    if (map.getSource(sourceId)) map.removeSource(sourceId);
  }
  if (wanted.length === 0) return;
  for (const entry of wanted) {
    const source = map.getSource(geoOverlaySourceId(entry.overlay.id)) as OverlaySource | undefined;
    const kept = source !== undefined && refreshSource(source, entry);
    if (!kept) {
      // Absent, or its kind changed (a project overlay now shadowing a
      // deployment one): rebuild, because a source cannot change type.
      removeOverlay(map, entry.overlay.id);
      addOverlay(map, entry);
    }
    map.setPaintProperty(geoOverlayLayerId(entry.overlay.id), "raster-opacity", entry.overlay.opacity);
  }
  const below: string[] = [];
  const above: string[] = [];
  for (const { overlay } of wanted) {
    (overlay.draw_order < 0 ? below : above).push(geoOverlayLayerId(overlay.id));
  }
  if (below.length > 0) stackBeneath(map, below, belowZonesAnchor(map));
  if (above.length > 0) stackBeneath(map, above, aboveZonesAnchor(map, map.getLayersOrder()));
}
