/**
 * Geofences and supplied route corridors, drawn by MapLibre rather than by deck.
 *
 * A zone is GROUND. That one fact decides everything here, and it is why this
 * layer lives on the other side of the pane's split from every mark: MapLibre
 * owns ground-level cartography -- the basemap, the terrain, the buildings, the
 * density surface -- and deck owns the graph drawn over it. A region of the
 * world belongs to the first.
 *
 * IT ALSO SETTLES THREE THINGS BY CONSTRUCTION rather than by care, which is
 * worth more than getting each of them right individually:
 *
 *   DRAPING   a MapLibre fill follows the terrain mesh natively. The obvious
 *             alternative -- a deck ``PolygonLayer`` with ``TerrainExtension``
 *             -- cannot work in this pane at all: that extension drapes onto a
 *             height map rendered by a DECK layer with ``operation: 'terrain'``,
 *             and there is no such layer here since MapLibre took the ground.
 *             It would attach, find nothing, and silently draw flat.
 *   DEPTH     inserted below the buildings in the style stack, a zone is under
 *             the buildings and under every mark by layer ORDER. It never
 *             touches ``GEO_OVERLAY_PARAMETERS``, so it cannot inherit the
 *             marks' deliberately depth-free stance by reflex.
 *   THE CLICK a MapLibre fill is not a deck pick target, so a polygon covering
 *             half the viewport is structurally incapable of swallowing the
 *             click that clears a selection. Selecting a zone is therefore an
 *             explicit hit test rather than something that happens by default;
 *             see ``geoZoneAt``.
 *
 * TWO LAYERS PER SOURCE, and the pairing is the point for polygons: a wash
 * that says a region is a thing, and a boundary that says exactly where it
 * stops. The same source also carries supplied LineStrings such as a routed
 * delivery corridor. The fill ignores those features; the line layer draws
 * them unchanged so the map shows source road geometry rather than a straight
 * relationship chord.
 */

import type { Map as MapLibreMap } from "maplibre-gl";
import type { Rgba } from "../nodeColorSource";

import type { GeoTheme } from "./geoBasemap";
import { GEO_BUILDINGS_LAYER_ID } from "./geoBuildings";
import {
  geoZoneStyle,
  geoZoneStyleFromColor,
  isGeoZoneKind,
} from "./geoZoneStyle";
import type { GeoStructure } from "./geoZonesApi";

/** The colour the map draws an entity's MARK in, by entity id, or null when
 *  the entity is not in the scene or is hidden there. */
export type ZoneEntityColor = (entityId: string) => Rgba | null;

/**
 * What decides a zone's colour, in order: a geofence's declared intent, then
 * the colour its entity already wears as a mark, then the neutral style.
 *
 * INTENT FIRST because an exclusion zone drawn in its type's palette colour
 * is a map that fails under pressure (see ``geoZoneStyle``). ENTITY COLOUR
 * SECOND so a shape follows the same "colour by" the marks follow: a
 * warning polygon coloured by severity, a county by a score. The mark and
 * its zone then never disagree, since both read one buffer.
 */
function zoneStyleFor(
  structure: GeoStructure,
  theme: GeoTheme,
  entityColor: ZoneEntityColor | undefined,
): ReturnType<typeof geoZoneStyle> {
  if (isGeoZoneKind(structure.zone_kind))
    return geoZoneStyle(structure.zone_kind, theme);
  const color = entityColor?.(structure.entity_id) ?? null;
  if (!color || color[3] === 0) return geoZoneStyle(structure.zone_kind, theme);
  return geoZoneStyleFromColor([color[0], color[1], color[2]]);
}

export const GEO_ZONE_SOURCE_ID = "lodge-geo-zones";
export const GEO_ZONE_FILL_LAYER_ID = "lodge-geo-zone-fill";
export const GEO_ZONE_LINE_LAYER_ID = "lodge-geo-zone-line";
/** The hover and selection wash over a polygon, and the outline that rings a
 *  hovered or selected polygon or widens a hovered or selected route. Both
 *  are driven by feature state, so marking a shape never rewrites the source. */
export const GEO_ZONE_HIGHLIGHT_FILL_LAYER_ID = "lodge-geo-zone-highlight-fill";
export const GEO_ZONE_HIGHLIGHT_LINE_LAYER_ID = "lodge-geo-zone-highlight-line";

/** The feature-state keys the highlight layers read. */
export type GeoZoneMark = "hover" | "selected";

const POLYGON_FILTER = [
  "any",
  ["==", ["geometry-type"], "Polygon"],
  ["==", ["geometry-type"], "MultiPolygon"],
];
const LINE_FILTER = [
  "any",
  ["==", ["geometry-type"], "LineString"],
  ["==", ["geometry-type"], "MultiLineString"],
];
const IS_SELECTED = ["boolean", ["feature-state", "selected"], false];
const IS_HOVERED = ["boolean", ["feature-state", "hover"], false];

/** The inputs a source was last built from, per map, so the ``idle`` re-sync
 *  after every pan is free when nothing changed. Rebuilding and re-uploading
 *  thousands of features each time a gesture settled was a visible hitch. */
const lastSynced = new WeakMap<
  MapLibreMap,
  {
    source: ReturnType<MapLibreMap["getSource"]>;
    data: GeoZoneFeatureCollection;
    structures: readonly GeoStructure[];
    theme: GeoTheme;
    entityColor: ZoneEntityColor | undefined;
  }
>();

/** Properties carried on each feature, for the paint expressions and for the
 *  hit test to read back. Kept to what is actually used: a feature's
 *  properties travel to the GPU and back through a query. */
interface GeoZoneFeatureProperties {
  entityId: string;
  label: string;
  line: string;
  fill: string;
  lineWidth: number;
  /** How much of the world this zone covers, in square degrees, so a click
   *  inside several nested shapes can resolve to the smallest. See
   *  ``zonePickArea``. */
  pickArea: number;
}

/**
 * How much of the world a zone covers, in square degrees, for hit ordering.
 *
 * Only ever compared against another zone's, never shown, so a planar shoelace
 * over lon/lat is the right tool: the cost of treating degrees as a plane is a
 * latitude-dependent scale factor, and two shapes being compared are, by
 * construction, overlapping the same click. Rank is what matters and rank
 * survives.
 *
 * Holes subtract, because a zone with a hole covers less. A LINE gets zero: it
 * has no area, and a click that lands within a route's few-pixel tolerance is
 * the most specific thing the operator could have meant, so it should win
 * against any polygon under it.
 */
// The same immutable geometry participates in sorting, drawing and picking.
const areas = new WeakMap<GeoStructure["geometry"], number>();
export function zonePickArea(geometry: GeoStructure["geometry"]): number {
  const known = areas.get(geometry);
  if (known !== undefined) return known;
  const area = computeZoneArea(geometry);
  areas.set(geometry, area);
  return area;
}
function computeZoneArea(geometry: GeoStructure["geometry"]): number {
  const ringArea = (ring: readonly (readonly number[])[]): number => {
    let sum = 0;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
      const a = ring[j];
      const b = ring[i];
      if (!a || !b) continue;
      sum += (a[0] ?? 0) * (b[1] ?? 0) - (b[0] ?? 0) * (a[1] ?? 0);
    }
    return Math.abs(sum) / 2;
  };
  const polygonArea = (
    polygon: readonly (readonly (readonly number[])[])[],
  ): number => {
    let total = 0;
    polygon.forEach((ring, index) => {
      const area = ringArea(ring);
      total += index === 0 ? area : -area;
    });
    return Math.max(total, 0);
  };
  const geom = geometry as { type?: string; coordinates?: unknown };
  if (geom.type === "Polygon") {
    return polygonArea((geom.coordinates ?? []) as never);
  }
  if (geom.type === "MultiPolygon") {
    return ((geom.coordinates ?? []) as never[]).reduce<number>(
      (total, polygon) => total + polygonArea(polygon as never),
      0,
    );
  }
  return 0;
}

/**
 * The zones in the order they should be PAINTED, back to front.
 *
 * Every zone lives in one MapLibre fill layer, so stacking is decided by the
 * order of the features in the source: later paints over earlier.
 *
 * Two rules, in this order:
 *
 *   1. ``draw_order`` from the type's ``geo_binding``, because stacking is an
 *      ontology question. A deployment that fills countries by a score and
 *      also draws weather warnings has to say which it wants to read, and the
 *      answer differs by deployment.
 *   2. Failing that, AREA DESCENDING, so the biggest shape goes down first.
 *      Nesting is the normal case here (every land alert sits inside a
 *      country), and without this a continent-sized fill buries everything
 *      inside it. This matches what picking already does, where the smallest
 *      shape under the cursor wins, so what you can see and what you can click
 *      agree.
 *
 * Stable within a tie: ``sort`` is stable in every engine this targets, so
 * equal zones keep the server's order and the map does not reshuffle between
 * refreshes.
 */
export function zonesInPaintOrder(
  structures: readonly GeoStructure[],
): GeoStructure[] {
  return [...structures].sort((a, b) => {
    const order = (a.draw_order ?? 0) - (b.draw_order ?? 0);
    if (order !== 0) return order;
    return zonePickArea(b.geometry) - zonePickArea(a.geometry);
  });
}

export interface GeoZoneFeatureCollection {
  type: "FeatureCollection";
  features: Array<{
    type: "Feature";
    id: string;
    properties: GeoZoneFeatureProperties;
    geometry: GeoStructure["geometry"];
  }>;
}

/**
 * The structures as one GeoJSON collection, with each zone's colours resolved
 * onto the feature.
 *
 * STYLE PER FEATURE RATHER THAN A PAINT EXPRESSION OVER ``zone_kind``, and the
 * reason is the unknown case: ``zone_kind`` is on the read route, so
 * every fence is currently unknown, and a ``match`` expression with a fallback
 * would put the fallback colour in the style while the REASON for it lived in
 * another file. Resolving in TypeScript keeps one function -- ``geoZoneStyle``
 * -- as the only place that decides what a kind looks like, including what an
 * absent one looks like.
 *
 * BOTH POLYGONS AND LINES. ``geometry_kind`` is a discriminator rather than a
 * hint: the fill paint is harmless for a LineString, while the line paint is
 * the authoritative rendering for both polygon boundaries and supplied route
 * corridors.
 */
export function geoZoneFeatures(
  structures: readonly GeoStructure[],
  theme: GeoTheme,
  entityColor?: ZoneEntityColor,
): GeoZoneFeatureCollection {
  const features: GeoZoneFeatureCollection["features"] = [];
  for (const structure of zonesInPaintOrder(structures)) {
    const style = zoneStyleFor(structure, theme, entityColor);
    const lineWidth =
      structure.geometry_kind === "line"
        ? Math.max(style.lineWidthPx, 4)
        : style.lineWidthPx;
    features.push({
      type: "Feature",
      id: structure.entity_id,
      properties: {
        entityId: structure.entity_id,
        label: structure.label,
        line: style.line,
        fill: style.fill,
        lineWidth,
        pickArea: zonePickArea(structure.geometry),
      },
      geometry: structure.geometry,
    });
  }
  return { type: "FeatureCollection", features };
}

/** Structures answered by the server that this renderer cannot draw. */
export function undrawableZoneCount(
  structures: readonly GeoStructure[],
): number {
  return structures.filter(
    (structure) =>
      structure.geometry_kind !== "polygon" &&
      structure.geometry_kind !== "line",
  ).length;
}

/**
 * Put the zones on the map, or take them off.
 *
 * Idempotent in both directions, for the reason the heatmap's sync is: it runs
 * from an effect that re-fires on every viewport answer, and MapLibre throws on
 * adding a source that exists and on removing a layer that does not.
 *
 * Returns whether the map now holds ``structures``: true once they are handed
 * to MapLibre (or there was nothing to draw), false while the style is still
 * loading and the sync has to be retried.
 */
export function syncGeoZones(
  map: MapLibreMap,
  structures: readonly GeoStructure[] | null,
  theme: GeoTheme,
  entityColor?: ZoneEntityColor,
): boolean {
  if (!map.isStyleLoaded()) return false;
  const zoneLayerIds = [
    GEO_ZONE_HIGHLIGHT_LINE_LAYER_ID,
    GEO_ZONE_HIGHLIGHT_FILL_LAYER_ID,
    GEO_ZONE_LINE_LAYER_ID,
    GEO_ZONE_FILL_LAYER_ID,
  ];
  const source = map.getSource(GEO_ZONE_SOURCE_ID);
  const hasSource = Boolean(source);
  const previous = lastSynced.get(map);
  const reusable = source && previous?.source === source && structures &&
    previous.structures === structures && previous.theme === theme &&
    zoneLayerIds.every((id) => map.getLayer(id));
  if (reusable && previous.entityColor === entityColor) {
    return true;
  }

  const data = structures
    ? geoZoneFeatures(structures, theme, entityColor)
    : null;
  if (!structures || !data || data.features.length === 0) {
    lastSynced.delete(map);
    // Layers before the source: MapLibre refuses to remove a source that a
    // layer still references, and the error is thrown rather than warned.
    for (const layerId of zoneLayerIds) {
      if (map.getLayer(layerId)) map.removeLayer(layerId);
    }
    if (hasSource) map.removeSource(GEO_ZONE_SOURCE_ID);
    return true;
  }
  // Layer changes can replace the color lookup without changing a single
  // rendered color. Avoid transferring and tiling the same geometry again.
  if (
    reusable &&
    data.features.every(({properties}, i) => {
      const old = previous.data.features[i].properties;
      return old.line === properties.line && old.fill === properties.fill &&
        old.lineWidth === properties.lineWidth;
    })
  ) {
    previous.entityColor = entityColor;
    return true;
  }

  if (hasSource) {
    // ``setData`` rather than remove-and-add: re-adding the source drops the
    // layers that reference it, so every pan would rebuild both.
    (
      map.getSource(GEO_ZONE_SOURCE_ID) as {
        setData?: (value: unknown) => void;
      }
    ).setData?.(data);
  } else {
    // deck and MapLibre both type GeoJSON strictly; the geometry here is the
    // server's own, handed over unmodified on purpose, so the cast is the
    // honest spelling of "this is whatever the route emitted".
    map.addSource(GEO_ZONE_SOURCE_ID, {
      type: "geojson",
      data: data as never,
      // Feature state is addressed by id, and an entity id is a string, which
      // MapLibre only accepts as an id through ``promoteId``.
      promoteId: "entityId",
    });
  }

  // UNDER THE BUILDINGS, which is the whole depth argument expressed as layer
  // order. Falls back to the first symbol layer -- and then to the top -- for a
  // style that extrudes nothing, so a deployment on Positron still gets its
  // zones under the place names rather than over them.
  const lineBeforeId = zoneLineInsertBeforeId(map);
  const fillBeforeId = map.getLayer(GEO_BUILDINGS_LAYER_ID)
    ? GEO_BUILDINGS_LAYER_ID
    : lineBeforeId;

  if (!map.getLayer(GEO_ZONE_FILL_LAYER_ID)) {
    map.addLayer(
      {
        id: GEO_ZONE_FILL_LAYER_ID,
        type: "fill",
        source: GEO_ZONE_SOURCE_ID,
        // A route is a LineString. MapLibre can otherwise interpret a fill
        // source's line as a closed area, making a road corridor look like a
        // translucent polygon.
        filter: POLYGON_FILTER as never,
        paint: {
          // Read off the feature rather than from a match expression; see
          // ``geoZoneFeatures``.
          "fill-color": ["get", "fill"] as never,
        },
      },
      fillBeforeId,
    );
  }
  if (!map.getLayer(GEO_ZONE_LINE_LAYER_ID)) {
    map.addLayer(
      {
        id: GEO_ZONE_LINE_LAYER_ID,
        type: "line",
        source: GEO_ZONE_SOURCE_ID,
        filter: LINE_FILTER as never,
        paint: {
          "line-color": ["get", "line"] as never,
          "line-width": ["get", "lineWidth"] as never,
        },
      },
      lineBeforeId,
    );
  }

  // The highlight wash sits directly over the zone fills, under the
  // buildings, so a hovered parcel brightens without covering what stands on
  // it. Same colour as the shape's own boundary, so the highlight reads as
  // "this shape, louder" rather than as a new overlay.
  if (!map.getLayer(GEO_ZONE_HIGHLIGHT_FILL_LAYER_ID)) {
    map.addLayer(
      {
        id: GEO_ZONE_HIGHLIGHT_FILL_LAYER_ID,
        type: "fill",
        source: GEO_ZONE_SOURCE_ID,
        filter: POLYGON_FILTER as never,
        paint: {
          "fill-color": ["get", "line"] as never,
          "fill-opacity": [
            "case",
            IS_SELECTED,
            0.38,
            IS_HOVERED,
            0.22,
            0,
          ] as never,
        },
      },
      fillBeforeId,
    );
  }
  // The ring, over the buildings and under the labels like the routes, so a
  // selected parcel's edge is never hidden by what stands on it. Drawn for
  // every geometry: a polygon's outline, and a route widened under its own
  // line.
  if (!map.getLayer(GEO_ZONE_HIGHLIGHT_LINE_LAYER_ID)) {
    map.addLayer(
      {
        id: GEO_ZONE_HIGHLIGHT_LINE_LAYER_ID,
        type: "line",
        source: GEO_ZONE_SOURCE_ID,
        layout: { "line-join": "round", "line-cap": "round" },
        paint: {
          "line-color": ["get", "line"] as never,
          "line-width": [
            "case",
            IS_SELECTED,
            ["+", ["get", "lineWidth"], 3],
            IS_HOVERED,
            ["+", ["get", "lineWidth"], 1.5],
            0,
          ] as never,
          "line-opacity": [
            "case",
            IS_SELECTED,
            1,
            IS_HOVERED,
            0.85,
            0,
          ] as never,
        },
      },
      lineBeforeId,
    );
  }

  // Route corridors are operational overlays, not ground fills. If they sit
  // below the basemap's building extrusions, a perfectly valid road-backed
  // route disappears into the city and looks like a broken geometry. Keep the
  // route line above buildings but below labels; the deck marks still render
  // above the entire MapLibre stack.
  if (map.getLayer(GEO_ZONE_HIGHLIGHT_LINE_LAYER_ID)) {
    map.moveLayer(GEO_ZONE_HIGHLIGHT_LINE_LAYER_ID, lineBeforeId);
  }
  if (map.getLayer(GEO_ZONE_LINE_LAYER_ID)) {
    map.moveLayer(GEO_ZONE_LINE_LAYER_ID, lineBeforeId);
  }
  lastSynced.set(map, { source: map.getSource(GEO_ZONE_SOURCE_ID), data, structures, theme, entityColor });
  return true;
}

/**
 * Sync the zones, and fade them in when this is a project's first answer.
 *
 * Returns true only when ``firstAnswer`` was handed to MapLibre on this call,
 * which is the moment the canvas ends its dot hold. A refresh, a style swap
 * and a retried sync pass ``firstAnswer`` false and never fade.
 */
export function syncGeoZoneAnswer(
  map: MapLibreMap,
  structures: readonly GeoStructure[] | null,
  theme: GeoTheme,
  entityColor: ZoneEntityColor | undefined,
  firstAnswer: boolean,
): boolean {
  const synced = syncGeoZones(map, structures, theme, entityColor);
  if (!synced || !firstAnswer) return false;
  fadeInGeoZones(map);
  return true;
}

/** How long a project's first shapes take to fade in. */
export const GEO_ZONE_FADE_MS = 180;
const ZONE_FADE_PROPERTIES = [
  [GEO_ZONE_FILL_LAYER_ID, "fill-opacity"],
  [GEO_ZONE_LINE_LAYER_ID, "line-opacity"],
] as const;

/**
 * Fade the zone layers in from transparent, for a project's first shapes.
 *
 * The layers are added at their normal opacity, so a style swap that re-adds
 * them can never leave them invisible. Only the first appearance fades: the
 * opacity drops to 0 at once, and after that frame is drawn it rises back
 * over ``GEO_ZONE_FADE_MS``, so the frames MapLibre spends tiling the new
 * source read as the shapes arriving. The rise waits for a drawn frame because
 * two paint changes inside one frame collapse to the last one, and the fade
 * would never be seen.
 */
export function fadeInGeoZones(map: MapLibreMap): void {
  const present = ZONE_FADE_PROPERTIES.filter(([layerId]) =>
    map.getLayer(layerId),
  );
  if (present.length === 0) return;
  for (const [layerId, property] of present) {
    map.setPaintProperty(layerId, `${property}-transition`, {
      duration: 0,
      delay: 0,
    });
    map.setPaintProperty(layerId, property, 0);
  }
  map.once("render", () => {
    for (const [layerId, property] of present) {
      if (!map.getLayer(layerId)) continue;
      map.setPaintProperty(layerId, `${property}-transition`, {
        duration: GEO_ZONE_FADE_MS,
        delay: 0,
      });
      map.setPaintProperty(layerId, property, 1);
    }
  });
}

/**
 * Move a hover or selection mark from one zone to another.
 *
 * Feature state outlives ``setData`` for an id that is still present, and is
 * dropped with the source on a style change, so the caller re-applies its
 * current marks after every sync. Ids the source does not hold are ignored by
 * MapLibre, which is what an entity without a shape needs.
 */
export function markGeoZone(
  map: MapLibreMap,
  mark: GeoZoneMark,
  previousId: string | null,
  nextId: string | null,
): void {
  if (!map.getSource(GEO_ZONE_SOURCE_ID)) return;
  if (previousId && previousId !== nextId) {
    map.setFeatureState(
      { source: GEO_ZONE_SOURCE_ID, id: previousId },
      { [mark]: false },
    );
  }
  if (nextId) {
    map.setFeatureState(
      { source: GEO_ZONE_SOURCE_ID, id: nextId },
      { [mark]: true },
    );
  }
}

/** Where the zone layers are inserted. Under the buildings when the style
 *  extrudes, under the first label otherwise, and on top when a style has
 *  neither -- in every case under the marks, which deck draws over the whole
 *  MapLibre stack. */
export function zoneInsertBeforeId(map: MapLibreMap): string | undefined {
  if (map.getLayer(GEO_BUILDINGS_LAYER_ID)) return GEO_BUILDINGS_LAYER_ID;
  return zoneLineInsertBeforeId(map);
}

/** Read layer order without serializing the large boundary data source. */
function zoneLineInsertBeforeId(map: MapLibreMap): string | undefined {
  if (map.getLayersOrder)
    return map
      .getLayersOrder()
      .find((id) => map.getLayer(id)?.type === "symbol");
  const layers = map.getStyle()?.layers ?? [];
  return layers.find((layer) => layer.type === "symbol")?.id;
}

/**
 * The zone under a screen point, if any.
 *
 * A MapLibre fill cannot be picked by deck, so selecting a zone is an explicit
 * hit test rather than something that happens by default. Two things this must
 * NOT do, both from failures this pane has already had:
 *
 *   IT MUST NOT STEAL THE CLEARING CLICK. Empty ground stays empty ground --
 *   the caller only consults this when deck found nothing, and a miss here
 *   returns null so the click goes on to clear the selection.
 *   IT MUST NOT FIGHT THE LASSO. In draw mode a click is a vertex; the caller
 *   does not consult this at all, which is the same stance the node layer takes.
 *
 * Queried against whichever zone layers are present. Routes are LineStrings,
 * so the line layer is the route's actual hit target; polygons still use their
 * fill. A query naming a layer that does not exist throws rather than
 * returning empty, hence the explicit presence check.
 */
export function geoZoneAt(
  map: MapLibreMap,
  point: { x: number; y: number },
): { entityId: string; label: string } | null {
  const layers = [GEO_ZONE_FILL_LAYER_ID, GEO_ZONE_LINE_LAYER_ID].filter(
    (layerId) => Boolean(map.getLayer(layerId)),
  );
  if (layers.length === 0) return null;
  const features = map.queryRenderedFeatures([point.x, point.y], { layers });
  // THE SMALLEST SHAPE UNDER THE CURSOR WINS, not the first one MapLibre
  // happens to return. Render order is by layer and source order, so a click
  // inside a weather warning that sits inside a country resolved to the
  // country: the operator aimed at the thing they could see and got the
  // continent it stands on. Nesting is the normal case here, not an edge one,
  // because every land alert is inside a country polygon.
  let best: { entityId: string; label: string; area: number } | null = null;
  for (const feature of features) {
    const properties = feature.properties as
      | Partial<GeoZoneFeatureProperties>
      | undefined;
    if (!properties?.entityId) continue;
    const area =
      typeof properties.pickArea === "number" &&
      Number.isFinite(properties.pickArea)
        ? properties.pickArea
        : Number.POSITIVE_INFINITY;
    if (best === null || area < best.area) {
      best = {
        entityId: properties.entityId,
        label: properties.label ?? "",
        area,
      };
    }
  }
  return best ? { entityId: best.entityId, label: best.label } : null;
}
