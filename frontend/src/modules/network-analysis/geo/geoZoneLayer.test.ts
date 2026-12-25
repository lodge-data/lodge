/**
 * The zone layers, and the four ways they go wrong without erroring.
 *
 * A fill paint on a LineString draws nothing and reports nothing, so a corridor
 * would silently vanish. A zone added above the buildings hides the city it is
 * drawn over. A sync that is not idempotent throws on the second viewport
 * answer, which is the first pan. And a hit test that matches empty ground
 * steals the click that clears a selection -- the one interaction the lead
 * named twice.
 */

import { describe, expect, it, vi } from "vitest";

import {
  GEO_ZONE_FILL_LAYER_ID,
  GEO_ZONE_HIGHLIGHT_FILL_LAYER_ID,
  GEO_ZONE_HIGHLIGHT_LINE_LAYER_ID,
  GEO_ZONE_LINE_LAYER_ID,
  GEO_ZONE_FADE_MS,
  GEO_ZONE_SOURCE_ID,
  geoZoneAt,
  markGeoZone,
  geoZoneFeatures,
  syncGeoZoneAnswer,
  syncGeoZones,
  undrawableZoneCount,
  zonePickArea,
  zonesInPaintOrder,
} from "./geoZoneLayer";
import { GEO_BUILDINGS_LAYER_ID } from "./geoBuildings";
import { geoZoneStyle } from "./geoZoneStyle";
import type { GeoStructure } from "./geoZonesApi";

const RING: [number, number][] = [
  [-105.27, 39.7],
  [-105.17, 39.7],
  [-105.17, 39.8],
  [-105.27, 39.8],
  [-105.27, 39.7],
];

function zone(overrides: Partial<GeoStructure> = {}): GeoStructure {
  return {
    entity_id: "a0000160-0000-4000-8000-000000000160",
    entity_type: "geofence",
    label: "Seed Zone (Golden)",
    geometry_kind: "polygon",
    geometry: { type: "Polygon", coordinates: [RING] },
    bounds: [-105.2711, 39.7055, -105.1711, 39.8055],
    ...overrides,
  };
}

function fakeMap(
  options: { buildings?: boolean; features?: unknown[]; styleLoaded?: boolean } = {},
) {
  const sources = new Map<string, { setData: (value: unknown) => void }>();
  const layers = new Map<string, unknown>();
  const onceHandlers: Array<{ type: string; handler: () => void }> = [];
  if (options.buildings) layers.set(GEO_BUILDINGS_LAYER_ID, {});
  const added: Array<{ id: string; before?: string }> = [];
  return {
    sources,
    layers,
    added,
    queried: [] as unknown[],
    onceHandlers,
    isStyleLoaded: () => options.styleLoaded ?? true,
    getSource: (id: string) => sources.get(id),
    getLayer: (id: string) => layers.get(id),
    getStyle: () => ({
      layers: [
        ...(options.buildings ? [{ id: GEO_BUILDINGS_LAYER_ID, type: "fill-extrusion" }] : []),
        { id: "place-city", type: "symbol" },
      ],
    }),
    addSource: vi.fn((id: string, spec: unknown) => {
      if (sources.has(id)) throw new Error(`source ${id} exists`);
      sources.set(id, { setData: vi.fn(), ...(spec as object) } as never);
    }),
    addLayer: vi.fn((spec: { id: string }, before?: string) => {
      if (layers.has(spec.id)) throw new Error(`layer ${spec.id} exists`);
      layers.set(spec.id, spec);
      added.push({ id: spec.id, before });
    }),
    removeSource: vi.fn((id: string) => {
      if (!sources.has(id)) throw new Error(`no source ${id}`);
      sources.delete(id);
    }),
    removeLayer: vi.fn((id: string) => {
      if (!layers.has(id)) throw new Error(`no layer ${id}`);
      layers.delete(id);
    }),
    moveLayer: vi.fn(),
    setPaintProperty: vi.fn(
      (id: string, property: string, value: unknown) => {
        const layer = layers.get(id) as { paint?: Record<string, unknown> } | undefined;
        if (layer) layer.paint = { ...layer.paint, [property]: value };
      },
    ),
    once: vi.fn((type: string, handler: () => void) => {
      onceHandlers.push({ type, handler });
    }),
    setFeatureState: vi.fn(),
    queryRenderedFeatures: vi.fn(() => options.features ?? []),
  };
}

describe("geoZoneFeatures", () => {
  it("hands the server's geometry through unmodified", () => {
    // Any transform here -- simplify, reproject, re-close a ring -- is a
    // difference between the boundary DRAWN and the boundary the rules
    // EVALUATE. That is the one thing a geofence renderer may not introduce.
    const structure = zone();
    const [feature] = geoZoneFeatures([structure], "dark").features;
    expect(feature.geometry).toBe(structure.geometry);
  });

  it("keeps a LineString for the shared line layer", () => {
    // The fill ignores a line, but the shared line layer draws it as supplied
    // road geometry. Dropping it would leave only a misleading straight graph
    // relationship on the geographic map.
    const features = geoZoneFeatures(
      [zone(), zone({ entity_id: "b", geometry_kind: "line" })],
      "dark",
    ).features;
    expect(features).toHaveLength(2);
    expect(undrawableZoneCount([zone({ geometry_kind: "line" })])).toBe(0);
    expect(features[1].properties.lineWidth).toBeGreaterThan(
      features[0].properties.lineWidth,
    );
  });

  it("resolves each zone's colours onto the feature", () => {
    const [feature] = geoZoneFeatures([zone({ zone_kind: "exclusion" })], "dark")
      .features;
    const expected = geoZoneStyle("exclusion", "dark");
    expect(feature.properties.line).toBe(expected.line);
    expect(feature.properties.fill).toBe(expected.fill);
  });

  it("draws a fence with no declared kind in the neutral style", () => {
    // Live rather than defensive: zone_kind is not on the read route yet, so
    // every fence arrives without one.
    const [feature] = geoZoneFeatures([zone()], "dark").features;
    expect(feature.properties.line).toBe(geoZoneStyle(undefined, "dark").line);
  });

  it("draws the kind's colour and nothing else decides it", () => {
    // `state` used to ride the wire here and is gone: nothing read it, and the
    // query behind it skipped branch scope, so inside a branch it could return
    // whichever of two rows arrived last while the alert panel -- which does
    // scope that table -- returned the other. A field nobody reads is not
    // worth a query that can disagree with another surface.
    const [feature] = geoZoneFeatures(
      [zone({ zone_kind: "exclusion" })],
      "dark",
    ).features;
    expect(feature.properties.fill).toBe(
      geoZoneStyle("exclusion", "dark").fill,
    );
  });

  it("colours a kindless zone the way its entity's mark is coloured", () => {
    const [feature] = geoZoneFeatures(
      [zone({ zone_kind: null })],
      "light",
      () => [200, 30, 40, 255],
    ).features;
    expect(feature!.properties.line).toBe("rgba(200,30,40,1)");
    expect(feature!.properties.fill).toMatch(/^rgba\(200,30,40,0\./);
  });

  it("lets a declared kind win over the entity colour", () => {
    const [feature] = geoZoneFeatures(
      [zone({ zone_kind: "exclusion" })],
      "light",
      () => [200, 30, 40, 255],
    ).features;
    expect(feature!.properties.fill).toBe(geoZoneStyle("exclusion", "light").fill);
  });

  it("falls back to the neutral style when the entity is hidden or unknown", () => {
    const hidden = geoZoneFeatures([zone({ zone_kind: null })], "light", () => [1, 2, 3, 0])
      .features[0]!;
    const unknown = geoZoneFeatures([zone({ zone_kind: null })], "light", () => null)
      .features[0]!;
    expect(hidden.properties.fill).toBe(geoZoneStyle(null, "light").fill);
    expect(unknown.properties.fill).toBe(geoZoneStyle(null, "light").fill);
  });

  it("carries the entity id, so a hit test can select what it found", () => {
    const [feature] = geoZoneFeatures([zone()], "dark").features;
    expect(feature.properties.entityId).toBe(zone().entity_id);
  });
});

describe("syncGeoZones", () => {
  it("puts fills under buildings and route lines above them", () => {
    // Fills are ground context and stay under the city. Route corridors are
    // operational overlays: hiding them below a 3D extrusion makes a valid
    // road-backed route look like broken geometry.
    const map = fakeMap({ buildings: true });
    syncGeoZones(map as never, [zone()], "dark");
    expect(map.added).toEqual([
      { id: GEO_ZONE_FILL_LAYER_ID, before: GEO_BUILDINGS_LAYER_ID },
      { id: GEO_ZONE_LINE_LAYER_ID, before: "place-city" },
      // The hover and selection wash sits with the fills, under the city; the
      // ring sits with the routes, over it.
      { id: GEO_ZONE_HIGHLIGHT_FILL_LAYER_ID, before: GEO_BUILDINGS_LAYER_ID },
      { id: GEO_ZONE_HIGHLIGHT_LINE_LAYER_ID, before: "place-city" },
    ]);
  });

  it("falls back to the first label layer on a style that extrudes nothing", () => {
    // Positron ships no fill-extrusion at all, and a zone over the place names
    // is as wrong there as one over the towers is on Liberty.
    const map = fakeMap({ buildings: false });
    syncGeoZones(map as never, [zone()], "dark");
    expect(map.added.every((entry) => entry.before === "place-city")).toBe(true);
  });

  it("is idempotent, because it re-runs on every viewport answer", () => {
    // MapLibre throws on adding a source that exists. The second call is the
    // first pan.
    const map = fakeMap({ buildings: true });
    syncGeoZones(map as never, [zone()], "dark");
    expect(() => syncGeoZones(map as never, [zone()], "dark")).not.toThrow();
    expect(map.addSource).toHaveBeenCalledTimes(1);
    expect(map.addLayer).toHaveBeenCalledTimes(4);
    expect(map.moveLayer).toHaveBeenCalledWith(
      GEO_ZONE_LINE_LAYER_ID,
      "place-city",
    );
  });

  it("removes the layers BEFORE the source", () => {
    // MapLibre refuses to remove a source a layer still references, and it
    // throws rather than warning.
    const map = fakeMap({ buildings: true });
    syncGeoZones(map as never, [zone()], "dark");
    syncGeoZones(map as never, null, "dark");
    const order = map.removeLayer.mock.invocationCallOrder[0];
    const sourceOrder = map.removeSource.mock.invocationCallOrder[0];
    expect(order).toBeLessThan(sourceOrder);
    expect(map.layers.has(GEO_ZONE_FILL_LAYER_ID)).toBe(false);
    expect(map.sources.has(GEO_ZONE_SOURCE_ID)).toBe(false);
  });

  it("stays removed when told twice", () => {
    const map = fakeMap({ buildings: true });
    syncGeoZones(map as never, null, "dark");
    expect(() => syncGeoZones(map as never, null, "dark")).not.toThrow();
  });

  it("draws a supplied route when every structure is a line", () => {
    const map = fakeMap({ buildings: true });
    syncGeoZones(map as never, [zone({ geometry_kind: "line" })], "dark");
    expect(map.addLayer).toHaveBeenCalledTimes(4);
  });

  it("does not re-upload unchanged shapes when the map settles", () => {
    // The sync runs on every ``idle``, which is every pan's end. Rebuilding
    // and re-uploading thousands of features there was a visible hitch.
    const map = fakeMap({ buildings: true });
    const structures = [zone()];
    syncGeoZones(map as never, structures, "dark");
    const source = map.sources.get(GEO_ZONE_SOURCE_ID)!;
    syncGeoZones(map as never, structures, "dark");
    expect(source.setData).not.toHaveBeenCalled();

    syncGeoZones(map as never, structures, "dark", () => null);
    expect(source.setData).not.toHaveBeenCalled();
    syncGeoZones(map as never, structures, "dark", () => [10, 120, 180, 255]);
    expect(source.setData).toHaveBeenCalledTimes(1);
    syncGeoZones(map as never, [zone()], "dark");
    expect(source.setData).toHaveBeenCalledTimes(2);
  });

  it("keys feature state on the entity id", () => {
    const map = fakeMap({ buildings: true });
    syncGeoZones(map as never, [zone()], "dark");
    expect(map.sources.get(GEO_ZONE_SOURCE_ID)).toMatchObject({
      promoteId: "entityId",
    });
  });
});

describe("markGeoZone", () => {
  it("moves a mark from the previous zone to the next", () => {
    const map = fakeMap({ buildings: true });
    syncGeoZones(map as never, [zone()], "dark");
    markGeoZone(map as never, "hover", "a", "b");
    expect(map.setFeatureState.mock.calls).toEqual([
      [{ source: GEO_ZONE_SOURCE_ID, id: "a" }, { hover: false }],
      [{ source: GEO_ZONE_SOURCE_ID, id: "b" }, { hover: true }],
    ]);
  });

  it("clears without marking anything when the pointer leaves every shape", () => {
    const map = fakeMap({ buildings: true });
    syncGeoZones(map as never, [zone()], "dark");
    markGeoZone(map as never, "selected", "a", null);
    expect(map.setFeatureState.mock.calls).toEqual([
      [{ source: GEO_ZONE_SOURCE_ID, id: "a" }, { selected: false }],
    ]);
  });

  it("does nothing before the zones exist", () => {
    const map = fakeMap({ buildings: true });
    markGeoZone(map as never, "hover", null, "a");
    expect(map.setFeatureState).not.toHaveBeenCalled();
  });
});

describe("geoZoneAt", () => {
  it("picks the SMALLEST shape when shapes are nested", () => {
    // The reported failure: clicking a weather warning selected the United
    // States. Every land alert sits inside a country polygon, so nesting is
    // the normal case, and MapLibre returns features in render order rather
    // than by size.
    const map = fakeMap({
      buildings: true,
      features: [
        { properties: { entityId: "usa", label: "United States", pickArea: 900 } },
        { properties: { entityId: "gale", label: "Gale Warning", pickArea: 4 } },
        { properties: { entityId: "state", label: "Alaska", pickArea: 120 } },
      ],
    });
    syncGeoZones(map as never, [zone()], "dark");
    expect(geoZoneAt(map as never, { x: 1, y: 1 })).toEqual({
      entityId: "gale",
      label: "Gale Warning",
    });
  });

  it("prefers a route, which has no area, over a polygon beneath it", () => {
    const map = fakeMap({
      buildings: true,
      features: [
        { properties: { entityId: "usa", label: "United States", pickArea: 900 } },
        { properties: { entityId: "cable", label: "Cable", pickArea: 0 } },
      ],
    });
    syncGeoZones(map as never, [zone()], "dark");
    expect(geoZoneAt(map as never, { x: 1, y: 1 })?.entityId).toBe("cable");
  });

  it("still answers when no feature carries an area", () => {
    const map = fakeMap({
      buildings: true,
      features: [{ properties: { entityId: "zone-1", label: "Seed Zone" } }],
    });
    syncGeoZones(map as never, [zone()], "dark");
    expect(geoZoneAt(map as never, { x: 1, y: 1 })?.entityId).toBe("zone-1");
  });

  it("answers the zone under the point", () => {
    const map = fakeMap({
      buildings: true,
      features: [{ properties: { entityId: "zone-1", label: "Seed Zone" } }],
    });
    syncGeoZones(map as never, [zone()], "dark");
    expect(geoZoneAt(map as never, { x: 10, y: 20 })).toEqual({
      entityId: "zone-1",
      label: "Seed Zone",
    });
  });

  it("answers null on empty ground, so the clearing click survives", () => {
    // The interaction the lead named twice. A miss here returns null and the
    // caller goes on to clear the selection; a zone covering half the viewport
    // must not swallow that.
    const map = fakeMap({ buildings: true, features: [] });
    syncGeoZones(map as never, [zone()], "dark");
    expect(geoZoneAt(map as never, { x: 10, y: 20 })).toBeNull();
  });

  it("does not query a layer that is not there", () => {
    // ``queryRenderedFeatures`` THROWS when it names a layer the style does not
    // have, so a pane with no zones would take the click handler down with it.
    const map = fakeMap({ buildings: true });
    expect(geoZoneAt(map as never, { x: 1, y: 2 })).toBeNull();
    expect(map.queryRenderedFeatures).not.toHaveBeenCalled();
  });

  it("queries both fills and route lines", () => {
    const map = fakeMap({ buildings: true, features: [] });
    syncGeoZones(map as never, [zone()], "dark");
    geoZoneAt(map as never, { x: 1, y: 2 });
    expect(map.queryRenderedFeatures).toHaveBeenCalledWith(
      [1, 2],
      { layers: [GEO_ZONE_FILL_LAYER_ID, GEO_ZONE_LINE_LAYER_ID] },
    );
    expect(map.layers.has(GEO_ZONE_LINE_LAYER_ID)).toBe(true);
  });

  it("selects a route when the click lands on its road line", () => {
    const map = fakeMap({
      buildings: true,
      features: [
        {
          properties: {
            entityId: "delivery-route",
            label: "Delivery route",
          },
        },
      ],
    });
    syncGeoZones(
      map as never,
      [zone({ entity_id: "delivery-route", geometry_kind: "line" })],
      "dark",
    );
    expect(geoZoneAt(map as never, { x: 10, y: 20 })).toEqual({
      entityId: "delivery-route",
      label: "Delivery route",
    });
  });

  it("answers null for a feature carrying no entity id", () => {
    const map = fakeMap({ buildings: true, features: [{ properties: {} }] });
    syncGeoZones(map as never, [zone()], "dark");
    expect(geoZoneAt(map as never, { x: 1, y: 2 })).toBeNull();
  });
});

describe("zonePickArea", () => {
  const square = (size: number) => ({
    type: "Polygon" as const,
    coordinates: [[[0, 0], [size, 0], [size, size], [0, size], [0, 0]]],
  });

  it("ranks a small shape below a large one", () => {
    expect(zonePickArea(square(1))).toBeLessThan(zonePickArea(square(10)));
  });

  it("measures a unit square as one square degree", () => {
    expect(zonePickArea(square(1))).toBeCloseTo(1, 6);
  });

  it("subtracts a hole, because a ring with a hole covers less", () => {
    const withHole = {
      type: "Polygon" as const,
      coordinates: [
        [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]],
        [[2, 2], [4, 2], [4, 4], [2, 4], [2, 2]],
      ],
    };
    expect(zonePickArea(withHole)).toBeCloseTo(100 - 4, 6);
  });

  it("sums the parts of a multi polygon", () => {
    const multi = {
      type: "MultiPolygon" as const,
      coordinates: [square(1).coordinates, square(2).coordinates],
    };
    expect(zonePickArea(multi)).toBeCloseTo(1 + 4, 6);
  });

  it("gives a line no area, so a route wins against any polygon under it", () => {
    expect(
      zonePickArea({ type: "LineString", coordinates: [[0, 0], [5, 5]] } as never),
    ).toBe(0);
  });

  it("is unchanged by winding direction", () => {
    const clockwise = {
      type: "Polygon" as const,
      coordinates: [[[0, 0], [0, 3], [3, 3], [3, 0], [0, 0]]],
    };
    expect(zonePickArea(clockwise)).toBeCloseTo(9, 6);
  });
});

describe("zonesInPaintOrder", () => {
  const box = (id: string, size: number, draw_order?: number): GeoStructure => ({
    entity_id: id,
    entity_type: "t",
    label: id,
    geometry_kind: "polygon",
    geometry: {
      type: "Polygon",
      coordinates: [[[0, 0], [size, 0], [size, size], [0, size], [0, 0]]],
    } as GeoStructure["geometry"],
    bounds: [0, 0, size, size],
    ...(draw_order === undefined ? {} : { draw_order }),
  });

  it("paints the biggest shape first so a small one is never buried", () => {
    const order = zonesInPaintOrder([box("small", 1), box("huge", 50), box("mid", 10)]);
    expect(order.map((z) => z.entity_id)).toEqual(["huge", "mid", "small"]);
  });

  it("lets the ontology override size", () => {
    // A country declared draw_order 10 deliberately sits above the warnings.
    const order = zonesInPaintOrder([
      box("warning", 1, 0),
      box("country", 50, 10),
    ]);
    expect(order.map((z) => z.entity_id)).toEqual(["warning", "country"]);
  });

  it("treats a missing draw_order as zero, so an older server is unchanged", () => {
    const order = zonesInPaintOrder([box("a", 1), box("b", 5, 0)]);
    expect(order.map((z) => z.entity_id)).toEqual(["b", "a"]);
  });

  it("does not mutate the caller's array", () => {
    const input = [box("small", 1), box("huge", 50)];
    zonesInPaintOrder(input);
    expect(input.map((z) => z.entity_id)).toEqual(["small", "huge"]);
  });
});

describe("syncGeoZones hand-off", () => {
  it("reports the answer handed over, or nothing to draw, and not a loading style", () => {
    expect(syncGeoZones(fakeMap() as never, [zone()], "dark")).toBe(true);
    expect(syncGeoZones(fakeMap() as never, [], "dark")).toBe(true);
    expect(syncGeoZones(fakeMap({ styleLoaded: false }) as never, [zone()], "dark")).toBe(false);
  });

  it("adds the zone layers at their normal opacity", () => {
    // A style swap re-adds the layers through this path, so a layer added
    // transparent would stay invisible after every swap.
    const map = fakeMap({ buildings: true });
    syncGeoZones(map as never, [zone()], "dark");
    const paint = (id: string) =>
      (map.layers.get(id) as { paint: Record<string, unknown> }).paint;
    expect(paint(GEO_ZONE_FILL_LAYER_ID)).not.toHaveProperty("fill-opacity");
    expect(paint(GEO_ZONE_LINE_LAYER_ID)).not.toHaveProperty("line-opacity");
  });
});

describe("syncGeoZoneAnswer", () => {
  const paint = (map: ReturnType<typeof fakeMap>, id: string) =>
    (map.layers.get(id) as { paint: Record<string, unknown> }).paint;

  it("fades a project's first shapes in from transparent", () => {
    const map = fakeMap({ buildings: true });
    expect(syncGeoZoneAnswer(map as never, [zone()], "dark", undefined, true)).toBe(true);
    // Dropped at once, with no transition, for the frame being drawn.
    expect(paint(map, GEO_ZONE_FILL_LAYER_ID)["fill-opacity"]).toBe(0);
    expect(paint(map, GEO_ZONE_FILL_LAYER_ID)["fill-opacity-transition"]).toEqual({
      duration: 0,
      delay: 0,
    });
    expect(paint(map, GEO_ZONE_LINE_LAYER_ID)["line-opacity"]).toBe(0);

    // Raised over the fade once that frame has rendered.
    expect(map.onceHandlers.map((entry) => entry.type)).toEqual(["render"]);
    map.onceHandlers[0]!.handler();
    expect(paint(map, GEO_ZONE_FILL_LAYER_ID)["fill-opacity"]).toBe(1);
    expect(paint(map, GEO_ZONE_FILL_LAYER_ID)["fill-opacity-transition"]).toEqual({
      duration: GEO_ZONE_FADE_MS,
      delay: 0,
    });
    expect(paint(map, GEO_ZONE_LINE_LAYER_ID)["line-opacity"]).toBe(1);
  });

  it("does not fade a refresh", () => {
    const map = fakeMap({ buildings: true });
    syncGeoZones(map as never, [zone()], "dark");
    expect(
      syncGeoZoneAnswer(map as never, [zone({ entity_id: "b" })], "dark", undefined, false),
    ).toBe(false);
    expect(map.setPaintProperty).not.toHaveBeenCalled();
    expect(map.once).not.toHaveBeenCalled();
  });

  it("waits for a loading style before ending the hold", () => {
    const map = fakeMap({ buildings: true, styleLoaded: false });
    expect(syncGeoZoneAnswer(map as never, [zone()], "dark", undefined, true)).toBe(false);
    expect(map.setPaintProperty).not.toHaveBeenCalled();
  });

  it("ends the hold at once for an answer with nothing flat to draw", () => {
    const map = fakeMap({ buildings: true });
    expect(syncGeoZoneAnswer(map as never, [], "dark", undefined, true)).toBe(true);
    expect(map.setPaintProperty).not.toHaveBeenCalled();
  });

  it("leaves zones visible when a style swap lands during the fade", () => {
    const map = fakeMap({ buildings: true });
    syncGeoZoneAnswer(map as never, [zone()], "dark", undefined, true);
    // The swap drops every layer; the next sync re-adds them at normal opacity.
    map.layers.clear();
    map.sources.clear();
    syncGeoZones(map as never, [zone()], "dark");
    expect(paint(map, GEO_ZONE_FILL_LAYER_ID)).not.toHaveProperty("fill-opacity");
    // The pending rise then lands on the re-added layers at full strength.
    map.onceHandlers[0]!.handler();
    expect(paint(map, GEO_ZONE_FILL_LAYER_ID)["fill-opacity"]).toBe(1);
    expect(paint(map, GEO_ZONE_LINE_LAYER_ID)["line-opacity"]).toBe(1);
  });
});

