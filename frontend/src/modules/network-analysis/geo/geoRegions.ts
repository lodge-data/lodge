/**
 * Regions mode: placed entities counted per country or state and drawn as a
 * filled choropleth.
 *
 * The fill is a MapLibre layer, not a deck layer, for the reason the density
 * surface is (see ``geoHeatmapLayer``): it belongs UNDER the basemap's place
 * names and among its land, which only the map's own layer stack can arrange.
 * Counts are taken on the client from the scene the pane is already drawing,
 * so they always agree with the filters, the clock and the hidden set on
 * screen; a server count would answer a different question the moment an
 * operator narrowed the pane.
 *
 * The geometry is added to the map once per boundary set and never re-sent
 * while that set stands: counts ride MapLibre feature state, so a scene
 * change costs one small state write per region instead of re-parsing a
 * 2.7 MB collection in the tile worker. The mixed level's set changes only
 * when the set of split countries does.
 *
 * Boundaries are Natural Earth (public domain), served by the API so an
 * embedded pane whose frame can only reach the API draws them too; see
 * ``backend/data/geo/README.md``.
 */

import type { Map as MapLibreMap } from "maplibre-gl";

import { apiFetch } from "@/api/client";
import {
  SEQUENTIAL_RAMP,
  pointInPolygon,
} from "@lodge-labs/gpu-graph";
import { GEO_COUNT_INK } from "./geoBasemap";
import { geoCountText } from "./geoClusters";
import { basemapTextFont, type GeoStyleLayer } from "./geoMapStyle";
import { isNodePlaced, type GeoScene } from "./geoScene";

/** Which boundaries are filled. ``auto`` follows the zoom; ``mixed`` draws the
 *  countries holding most of the entities by their states and everything
 *  else by country, which is what a map of one country's diaspora wants. */
export type GeoRegionLevel = "auto" | "country" | "state" | "mixed";
export type GeoRegionKind = "country" | "state";

export const GEO_REGION_LEVELS: readonly GeoRegionLevel[] = ["auto", "mixed", "country", "state"];

export function parseGeoRegionLevel(value: unknown): GeoRegionLevel | null {
  return (GEO_REGION_LEVELS as readonly unknown[]).includes(value)
    ? (value as GeoRegionLevel)
    : null;
}

/** Below this zoom "auto" draws countries; at or above it, states. A continent
 *  view filled by 4,600 provinces reads as noise; a country view filled by one
 *  colour says nothing. */
export const GEO_REGION_STATE_ZOOM = 4;

/** The boundary sets a level needs loaded. */
export function regionKindsFor(level: GeoRegionLevel, zoom: number): GeoRegionKind[] {
  if (level === "mixed") return ["country", "state"];
  if (level !== "auto") return [level];
  return [zoom >= GEO_REGION_STATE_ZOOM ? "state" : "country"];
}

/** In the mixed level, a country is drawn by its states once it holds this
 *  share of the counted entities; the busiest country always is. */
export const MIXED_SPLIT_SHARE = 0.2;

export function splitCountries(countryCounts: RegionCounts): Set<string> {
  const split = new Set<string>();
  let busiest: string | null = null;
  let busiestCount = 0;
  for (const [id, members] of countryCounts.members) {
    if (members.length >= countryCounts.counted * MIXED_SPLIT_SHARE) split.add(id);
    if (members.length > busiestCount) {
      busiest = id;
      busiestCount = members.length;
    }
  }
  if (busiest) split.add(busiest);
  return split;
}

/** Countries not in ``split`` plus the states of the ones that are, as one
 *  indexed boundary set. State features name their country in ``country``. */
export function mixedBoundaries(
  countries: RegionBoundaries,
  states: RegionBoundaries,
  split: ReadonlySet<string>,
): RegionBoundaries {
  const features = [
    ...countries.collection.features.filter((feature) => !split.has(feature.properties.id)),
    ...states.collection.features.filter((feature) => split.has(feature.properties.country)),
  ];
  return indexRegionBoundaries("state", { type: "FeatureCollection", features });
}

type Ring = [number, number][];
export interface RegionFeature {
  type: "Feature";
  properties: { id: string; name: string; country: string };
  geometry:
    | { type: "Polygon"; coordinates: Ring[] }
    | { type: "MultiPolygon"; coordinates: Ring[][] };
}
export interface RegionCollection {
  type: "FeatureCollection";
  features: RegionFeature[];
}

/** A boundary set with the spatial index the counting pass needs. */
export interface RegionBoundaries {
  kind: GeoRegionKind;
  collection: RegionCollection;
  /** Per feature: [minLon, minLat, maxLon, maxLat]. */
  bounds: Array<[number, number, number, number]>;
  /** Feature indices per whole degree of longitude (0..359 for -180..180), so a
   *  node is tested against the handful of regions under its meridian rather
   *  than all 4,600 provinces. */
  lonBuckets: number[][];
  /** By region id: where its count is written, the centroid of its largest
   *  outer ring. The largest ring rather than the bounding box, so France's
   *  number lands in France rather than in the Atlantic between it and
   *  Guiana. */
  labelAnchors: Map<string, [number, number]>;
}

/** Signed shoelace area and centroid of one ring, in degrees. */
function ringCentroid(ring: Ring): { area: number; centroid: [number, number] } {
  let twiceArea = 0, cx = 0, cy = 0;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
    const [xi, yi] = ring[i]!;
    const [xj, yj] = ring[j]!;
    const cross = xj * yi - xi * yj;
    twiceArea += cross;
    cx += (xj + xi) * cross;
    cy += (yj + yi) * cross;
  }
  if (twiceArea === 0) return { area: 0, centroid: ring[0] ?? [0, 0] };
  return { area: Math.abs(twiceArea) / 2, centroid: [cx / (3 * twiceArea), cy / (3 * twiceArea)] };
}

export function featureLabelAnchor(feature: RegionFeature): [number, number] {
  let best: { area: number; centroid: [number, number] } | null = null;
  for (const ring of outerRings(feature)) {
    const candidate = ringCentroid(ring);
    if (!best || candidate.area > best.area) best = candidate;
  }
  return best?.centroid ?? [0, 0];
}

const boundariesCache = new Map<GeoRegionKind, Promise<RegionBoundaries>>();

function* outerRings(feature: RegionFeature): Generator<Ring> {
  if (feature.geometry.type === "Polygon") {
    yield feature.geometry.coordinates[0] ?? [];
    return;
  }
  for (const polygon of feature.geometry.coordinates) yield polygon[0] ?? [];
}

const bucketOf = (lon: number): number => Math.max(0, Math.min(359, Math.floor(lon + 180)));

export function indexRegionBoundaries(
  kind: GeoRegionKind,
  collection: RegionCollection,
): RegionBoundaries {
  const lonBuckets: number[][] = Array.from({ length: 360 }, () => []);
  const labelAnchors = new Map(collection.features.map((f) => [f.properties.id, featureLabelAnchor(f)]));
  const bounds = collection.features.map((feature, index) => {
    let minLon = Infinity, minLat = Infinity, maxLon = -Infinity, maxLat = -Infinity;
    for (const ring of outerRings(feature)) {
      for (const [lon, lat] of ring) {
        if (lon < minLon) minLon = lon;
        if (lon > maxLon) maxLon = lon;
        if (lat < minLat) minLat = lat;
        if (lat > maxLat) maxLat = lat;
      }
    }
    if (minLon <= maxLon) {
      for (let b = bucketOf(minLon); b <= bucketOf(maxLon); b += 1) lonBuckets[b]!.push(index);
    }
    return [minLon, minLat, maxLon, maxLat] as [number, number, number, number];
  });
  return { kind, collection, bounds, lonBuckets, labelAnchors };
}

/** The boundaries for one level, fetched once per page through the API. */
export function loadRegionBoundaries(kind: GeoRegionKind): Promise<RegionBoundaries> {
  let pending = boundariesCache.get(kind);
  if (!pending) {
    pending = apiFetch<RegionCollection>(`/network/geo/regions/${kind}`).then((collection) =>
      indexRegionBoundaries(kind, collection),
    );
    pending.catch(() => boundariesCache.delete(kind));
    boundariesCache.set(kind, pending);
  }
  return pending;
}

/** Outer rings only: a hole (an enclave) is another region's outer ring and
 *  the point is counted there as well; that double count is accepted over a
 *  hole test the simplified data would get wrong at its edges. Whole polygons
 *  win over holes by taking the FIRST containing feature. */
function featureContains(feature: RegionFeature, lon: number, lat: number): boolean {
  for (const ring of outerRings(feature)) {
    if (pointInPolygon([lon, lat], ring)) return true;
  }
  return false;
}

export interface RegionCounts {
  kind: GeoRegionKind;
  /** Region id -> scene indices of the placed entities inside it. */
  members: Map<string, number[]>;
  /** Placed entities inside some region. */
  counted: number;
  /** Placed entities that fell inside no region (at sea, or off the data). */
  unassigned: number;
  max: number;
}

/** Count the scene's placed entities per region: one pass over the nodes, the
 *  longitude bucket and bounds as prefilters, then the ray cast on survivors. */
export function countEntitiesByRegion(scene: GeoScene, boundaries: RegionBoundaries): RegionCounts {
  const members = new Map<string, number[]>();
  let unassigned = 0;
  let counted = 0;
  let max = 0;
  const { features } = boundaries.collection;
  for (let index = 0; index < scene.nodeCount; index += 1) {
    if (!isNodePlaced(scene, index)) continue;
    const lon = scene.nodePositions[index * 3] ?? Number.NaN;
    const lat = scene.nodePositions[index * 3 + 1] ?? Number.NaN;
    if (!Number.isFinite(lon) || !Number.isFinite(lat)) continue;
    let hit: string | null = null;
    for (const f of boundaries.lonBuckets[bucketOf(lon)] ?? []) {
      const [minLon, minLat, maxLon, maxLat] = boundaries.bounds[f]!;
      if (lon < minLon || lon > maxLon || lat < minLat || lat > maxLat) continue;
      if (featureContains(features[f]!, lon, lat)) {
        hit = features[f]!.properties.id;
        break;
      }
    }
    if (hit === null) {
      unassigned += 1;
      continue;
    }
    counted += 1;
    const list = members.get(hit);
    const size = list ? list.push(index) : (members.set(hit, [index]), 1);
    if (size > max) max = size;
  }
  return { kind: boundaries.kind, members, counted, unassigned, max };
}

/** How a region name is matched to an entity name when geometry cannot: case,
 *  accents and punctuation folded, so "Côte d'Ivoire" meets "Cote dIvoire". */
export function normalizeRegionName(name: string): string {
  return name
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

/**
 * Which entity STANDS FOR each region: the scene node of ``entityType`` whose
 * placed point lies inside it, found by the same containment pass the counts
 * come from, so a country entity is its own region's member for free.
 *
 * A country whose centroid falls at sea (an archipelago, a concave coast) is
 * counted into no region or a neighbour's, so a region with no member of the
 * type falls back to the entity whose name matches the boundary's. Name is the
 * fallback and not the rule because Natural Earth and an operator's ontology
 * spell a few countries differently, whereas a point inside a polygon is not
 * a matter of spelling. Regions with neither stay unkeyed and unfilled.
 */
export function regionEntityIndex(
  scene: GeoScene,
  counts: RegionCounts,
  boundaries: RegionBoundaries,
  entityType: string,
): Map<string, number> {
  const byName = new Map<string, number>();
  for (let index = 0; index < scene.nodeCount; index += 1) {
    if (scene.getNodeEntityType(index) !== entityType) continue;
    const key = normalizeRegionName(scene.getNodeLabel(index));
    if (key && !byName.has(key)) byName.set(key, index);
  }
  const keyed = new Map<string, number>();
  for (const feature of boundaries.collection.features) {
    const id = feature.properties.id;
    const member = counts.members
      .get(id)
      ?.find((index) => scene.getNodeEntityType(index) === entityType);
    const index = member ?? byName.get(normalizeRegionName(feature.properties.name));
    if (index !== undefined) keyed.set(id, index);
  }
  return keyed;
}

export interface RegionValues {
  /** Region id -> the keyed entity's value. Regions whose entity has no value
   *  are absent, and draw as unfilled. */
  values: Map<string, number>;
  min: number;
  max: number;
}

/** Read the keyed entity's value for every region that has one. ``NaN`` is the
 *  binary format's "no value" and leaves the region out. */
export function regionEntityValues(
  entityByRegion: Map<string, number>,
  valueAt: (index: number) => number,
): RegionValues {
  const values = new Map<string, number>();
  let min = Infinity;
  let max = -Infinity;
  for (const [id, index] of entityByRegion) {
    const value = valueAt(index);
    if (!Number.isFinite(value)) continue;
    values.set(id, value);
    if (value < min) min = value;
    if (value > max) max = value;
  }
  if (values.size === 0) return { values, min: 0, max: 0 };
  return { values, min, max };
}

/** A region's value written on it: whole numbers as they are, others to one
 *  decimal, thousands compacted the way counts are. */
export function regionValueText(value: number): string {
  if (Math.abs(value) >= 1000) return geoCountText(Math.round(value));
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

export const GEO_REGION_SOURCE_ID = "lodge-regions-source";
export const GEO_REGION_FILL_LAYER_ID = "lodge-regions-fill";
export const GEO_REGION_LINE_LAYER_ID = "lodge-regions-line";
export const GEO_REGION_LABEL_SOURCE_ID = "lodge-regions-labels";
export const GEO_REGION_LABEL_LAYER_ID = "lodge-regions-count";

/** A label point: one region's reading, placed at its anchor. */
export interface RegionCountLabel {
  type: "Feature";
  geometry: { type: "Point"; coordinates: [number, number] };
  properties: { id: string; label: string };
}

export interface RegionCountLabelCollection {
  type: "FeatureCollection";
  features: RegionCountLabel[];
}

/** One point per filled region carrying the reading written on it: the
 *  keyed entity's value on a map keyed to an entity property, otherwise the
 *  member count. Small (only filled regions), so it is re-sent whole
 *  whenever the readings change. */
export function regionLabelCollection(
  boundaries: RegionBoundaries,
  counts: RegionCounts,
  values: RegionValues | null,
): RegionCountLabelCollection {
  const readings: Iterable<[string, string]> = values
    ? [...values.values].map(([id, value]): [string, string] => [id, regionValueText(value)])
    : [...counts.members]
        .filter(([, members]) => members.length > 0)
        .map(([id, members]): [string, string] => [id, geoCountText(members.length)]);
  const features: RegionCountLabel[] = [];
  for (const [id, label] of readings) {
    const anchor = boundaries.labelAnchors.get(id);
    if (!anchor) continue;
    features.push({
      type: "Feature",
      geometry: { type: "Point", coordinates: anchor },
      properties: { id, label },
    });
  }
  return { type: "FeatureCollection", features };
}

/**
 * The fill colour expression for a map keyed to an entity property: the same
 * ramp, LINEAR over the property's range rather than the log of a count. A
 * score already sits on the scale its author chose; compressing it would
 * flatten exactly the differences the map exists to show. A degenerate range
 * (every region alike, or one region) paints the ramp's top so the one valued
 * region still reads as filled.
 */
export function regionValueFillColorExpression(min: number, max: number): unknown[] {
  const last = SEQUENTIAL_RAMP.length - 1;
  const span = max - min;
  if (!(span > 0)) {
    const [r, g, b] = SEQUENTIAL_RAMP[last]!;
    return ["literal", `rgb(${r},${g},${b})`];
  }
  const stops: unknown[] = [];
  SEQUENTIAL_RAMP.forEach(([r, g, b], index) => {
    stops.push(min + (index / last) * span, `rgb(${r},${g},${b})`);
  });
  return ["interpolate", ["linear"], ["coalesce", ["feature-state", "value"], min], ...stops];
}

/**
 * The fill colour expression: the pane's sequential ramp over the log of a
 * region's count, read from feature state, with ``max`` folded in so the
 * densest region is always the ramp's top. Zero (or no state) is transparent
 * through the layer's opacity, so an uncounted region shows only its outline.
 */
export function regionFillColorExpression(max: number): unknown[] {
  const top = Math.log1p(Math.max(1, max));
  const last = SEQUENTIAL_RAMP.length - 1;
  const stops: unknown[] = [];
  SEQUENTIAL_RAMP.forEach(([r, g, b], index) => {
    stops.push((index / last) * top, `rgb(${r},${g},${b})`);
  });
  return [
    "interpolate",
    ["linear"],
    ["ln", ["+", 1, ["coalesce", ["feature-state", "count"], 0]]],
    ...stops,
  ];
}

const REGION_COUNT_OPACITY = ["case", [">", ["coalesce", ["feature-state", "count"], 0], 0], 0.65, 0];
/** A valued region fills; one with no value shows only its outline. Keyed on
 *  its own flag rather than the value, since a value of zero is a reading. */
const REGION_VALUE_OPACITY = ["case", ["==", ["coalesce", ["feature-state", "hasValue"], 0], 1], 0.65, 0];

/**
 * Make sure the level's geometry and its two layers are on the map, beneath
 * the basemap's place names. Adds nothing when they already are, so it is
 * safe to call from ``styledata`` (a style swap drops every custom layer) as
 * often as MapLibre fires it. Returns whether anything was added.
 */
export function ensureGeoRegionLayers(
  map: MapLibreMap,
  boundaries: RegionBoundaries,
  theme: "light" | "dark",
): boolean {
  if (!map.isStyleLoaded()) return false;
  let added = false;
  const source = map.getSource(GEO_REGION_SOURCE_ID) as
    | { _data?: unknown; setData?: (value: unknown) => void }
    | undefined;
  const tagged = map as unknown as { __lodgeRegionBoundaries?: RegionBoundaries };
  if (!source) {
    map.addSource(GEO_REGION_SOURCE_ID, {
      type: "geojson",
      data: boundaries.collection as never,
      promoteId: "id",
    });
    added = true;
  } else if (tagged.__lodgeRegionBoundaries !== boundaries) {
    source.setData?.(boundaries.collection);
    added = true;
  }
  tagged.__lodgeRegionBoundaries = boundaries;
  if (!map.getLayer(GEO_REGION_FILL_LAYER_ID)) {
    const firstSymbol = (map.getStyle()?.layers ?? []).find((layer) => layer.type === "symbol")?.id;
    map.addLayer(
      {
        id: GEO_REGION_FILL_LAYER_ID,
        type: "fill",
        source: GEO_REGION_SOURCE_ID,
        paint: {
          "fill-color": regionFillColorExpression(1) as never,
          "fill-opacity": REGION_COUNT_OPACITY as never,
        },
      },
      firstSymbol,
    );
    map.addLayer(
      {
        id: GEO_REGION_LINE_LAYER_ID,
        type: "line",
        source: GEO_REGION_SOURCE_ID,
        paint: { "line-color": regionLineColor(theme), "line-width": 0.6 },
      },
      firstSymbol,
    );
    added = true;
  }
  return added;
}

export function regionLineColor(theme: "light" | "dark"): string {
  return theme === "dark" ? "rgba(255,255,255,0.35)" : "rgba(0,0,0,0.3)";
}

/**
 * Write each region's reading into feature state and colour the fills by it:
 * the keyed entity's value over the property's range when ``values`` is
 * given, otherwise the member count over the log of the max. The count is
 * always written, so hover and the member select keep working on a keyed
 * map. Every region is written, empty or unkeyed ones with the flag off, so
 * a region that emptied or whose entity lost its value stops filling.
 */
export function applyGeoRegionFills(
  map: MapLibreMap,
  boundaries: RegionBoundaries,
  counts: RegionCounts,
  values: RegionValues | null,
  theme: "light" | "dark",
): void {
  if (!map.getLayer(GEO_REGION_FILL_LAYER_ID)) return;
  for (const feature of boundaries.collection.features) {
    const id = feature.properties.id;
    const value = values?.values.get(id);
    map.setFeatureState(
      { source: GEO_REGION_SOURCE_ID, id },
      {
        count: counts.members.get(id)?.length ?? 0,
        value: value ?? null,
        hasValue: value === undefined ? 0 : 1,
      },
    );
  }
  const fillColor = values
    ? regionValueFillColorExpression(values.min, values.max)
    : regionFillColorExpression(counts.max);
  const opacity = values ? REGION_VALUE_OPACITY : REGION_COUNT_OPACITY;
  map.setPaintProperty(GEO_REGION_FILL_LAYER_ID, "fill-color", fillColor as never);
  map.setPaintProperty(GEO_REGION_FILL_LAYER_ID, "fill-opacity", opacity as never);
  map.setPaintProperty(GEO_REGION_LINE_LAYER_ID, "line-color", regionLineColor(theme));
}

const rgba = ([r, g, b, a]: [number, number, number, number]): string => `rgba(${r},${g},${b},${a / 255})`;

/** The numbers on the fills: on top of everything, since they are the
 *  reading the mode exists for, in the pane's own count ink so they hold on
 *  any ramp colour. ``null`` takes them off. Its own step, not part of the
 *  count write, so the toggle costs one layer and not a feature-state pass. */
export function syncGeoRegionCountLabels(
  map: MapLibreMap,
  data: RegionCountLabelCollection | null,
  theme: "light" | "dark",
): void {
  const source = map.getSource(GEO_REGION_LABEL_SOURCE_ID) as
    | { setData?: (value: unknown) => void }
    | undefined;
  if (!data) {
    if (map.getLayer(GEO_REGION_LABEL_LAYER_ID)) map.removeLayer(GEO_REGION_LABEL_LAYER_ID);
    if (source) map.removeSource(GEO_REGION_LABEL_SOURCE_ID);
    return;
  }
  if (source) source.setData?.(data);
  else map.addSource(GEO_REGION_LABEL_SOURCE_ID, { type: "geojson", data: data as never });
  const ink = rgba(GEO_COUNT_INK[theme].ink);
  const halo = rgba(GEO_COUNT_INK[theme].halo);
  if (!map.getLayer(GEO_REGION_LABEL_LAYER_ID)) {
    map.addLayer({
      id: GEO_REGION_LABEL_LAYER_ID,
      type: "symbol",
      source: GEO_REGION_LABEL_SOURCE_ID,
      layout: {
        "text-field": ["get", "label"],
        "text-size": 12,
        "text-font": basemapTextFont(map.getStyle().layers as GeoStyleLayer[]) as never,
      },
      paint: { "text-color": ink, "text-halo-color": halo, "text-halo-width": 1.2 },
    });
  } else {
    map.setPaintProperty(GEO_REGION_LABEL_LAYER_ID, "text-color", ink);
    map.setPaintProperty(GEO_REGION_LABEL_LAYER_ID, "text-halo-color", halo);
  }
}

/** Take the fills off the map. Idempotent, like the density surface. */
export function removeGeoRegionLayers(map: MapLibreMap): void {
  for (const id of [GEO_REGION_FILL_LAYER_ID, GEO_REGION_LINE_LAYER_ID, GEO_REGION_LABEL_LAYER_ID]) {
    if (map.getLayer(id)) map.removeLayer(id);
  }
  for (const id of [GEO_REGION_SOURCE_ID, GEO_REGION_LABEL_SOURCE_ID]) {
    if (map.getSource(id)) map.removeSource(id);
  }
  delete (map as unknown as { __lodgeRegionBoundaries?: RegionBoundaries }).__lodgeRegionBoundaries;
}

/** The region under a screen point, or null. Consulted by the pane's click
 *  handler the way ``geoZoneAt`` is: a fill is not a deck pick target. */
export function geoRegionAt(
  map: MapLibreMap,
  point: { x: number; y: number },
): { id: string; name: string } | null {
  if (!map.getLayer(GEO_REGION_FILL_LAYER_ID)) return null;
  const features = map.queryRenderedFeatures([point.x, point.y], {
    layers: [GEO_REGION_FILL_LAYER_ID],
  });
  const properties = features[0]?.properties as { id?: string; name?: string } | undefined;
  return properties?.id ? { id: properties.id, name: properties.name ?? properties.id } : null;
}
