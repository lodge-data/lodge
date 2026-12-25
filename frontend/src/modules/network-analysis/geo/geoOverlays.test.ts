import { describe, expect, it, vi } from "vitest";
import { BASE_URL } from "@/api/client";
import { GEO_BUILDINGS_LAYER_ID } from "./geoBuildings";
import {
  geoOverlayCorners,
  geoOverlayLayerId,
  geoOverlaySourceId,
  geoOverlayTileUrl,
  selectGeoOverlayFrame,
  syncGeoOverlays,
  type GeoImageOverlay,
  type GeoTileOverlay,
} from "./geoOverlays";
import { GEO_ZONE_FILL_LAYER_ID, GEO_ZONE_LINE_LAYER_ID } from "./geoZoneLayer";

const frames = [
  { time: 1000, token: "a", nowcast: false },
  { time: 1600, token: "b", nowcast: false },
  { time: 2200, token: "c", nowcast: true },
];

function radar(overrides: Partial<GeoTileOverlay> = {}): GeoTileOverlay {
  return {
    kind: "tiles",
    id: "radar",
    provider: "rainviewer",
    label: "Precipitation radar",
    attribution: "RainViewer",
    opacity: 0.7,
    draw_order: 0,
    tile_size: 256,
    max_zoom: 12,
    tile_template: "radar/{token}/{z}/{x}/{y}.png",
    frames,
    ...overrides,
  };
}

function image(overrides: Partial<GeoImageOverlay> = {}): GeoImageOverlay {
  return {
    kind: "image",
    id: "noise",
    provider: "project",
    label: "Modelled noise",
    attribution: "",
    opacity: 0.6,
    draw_order: 10,
    image_url: "noise/image/v1.png",
    bounds: [-77.62, 37.05, -77.58, 37.08],
    legend: { title: "dBA", stops: [{ color: "#fde725", label: "55" }] },
    ...overrides,
  };
}

describe("selectGeoOverlayFrame", () => {
  it("shows the newest observed frame when the pane is live", () => {
    expect(selectGeoOverlayFrame(frames, null)?.token).toBe("b");
  });

  it("shows the newest frame at or before the playhead, forecasts included", () => {
    expect(selectGeoOverlayFrame(frames, 1700)?.token).toBe("b");
    expect(selectGeoOverlayFrame(frames, 2200)?.token).toBe("c");
    expect(selectGeoOverlayFrame(frames, 999)).toBeNull();
  });

  it("has nothing to show for an overlay with no frames", () => {
    expect(selectGeoOverlayFrame([], null)).toBeNull();
  });
});

type FakeSource = {
  type: string;
  tiles?: string[];
  url?: string;
  coordinates?: unknown;
  setTiles: (tiles: string[]) => void;
  updateImage: (options: { url: string; coordinates: unknown }) => void;
};

/** A map whose style keeps a real, ordered layer stack. */
function fakeMap(initial: Array<{ id: string; type: string }>) {
  const style = [...initial];
  const sources = new Map<string, FakeSource>();
  const paint = new Map<string, number>();
  const insert = (layer: { id: string; type: string }, before?: string) => {
    const index = before === undefined ? -1 : style.findIndex((entry) => entry.id === before);
    if (index < 0) style.push(layer);
    else style.splice(index, 0, layer);
  };
  const map = {
    isStyleLoaded: () => true,
    getStyle: () => ({ layers: style.map((layer) => ({ ...layer })) }),
    getLayersOrder: () => style.map((layer) => layer.id),
    getSource: (id: string) => sources.get(id),
    getLayer: (id: string) => style.find((layer) => layer.id === id),
    addSource: vi.fn((id: string, spec: Record<string, unknown>) => {
      const source: FakeSource = {
        type: spec.type as string,
        tiles: spec.tiles as string[] | undefined,
        url: spec.url as string | undefined,
        coordinates: spec.coordinates,
        setTiles: (tiles) => {
          source.tiles = tiles;
        },
        updateImage: ({ url, coordinates }) => {
          source.url = url;
          source.coordinates = coordinates;
        },
      };
      sources.set(id, source);
    }),
    addLayer: vi.fn(
      (layer: { id: string; type: string; paint: Record<string, number> }, before?: string) => {
        insert({ id: layer.id, type: layer.type }, before);
        paint.set(layer.id, layer.paint["raster-opacity"]!);
      },
    ),
    moveLayer: vi.fn((id: string, before?: string) => {
      const index = style.findIndex((layer) => layer.id === id);
      const [layer] = style.splice(index, 1);
      insert(layer!, before);
    }),
    removeLayer: vi.fn((id: string) => {
      style.splice(
        style.findIndex((layer) => layer.id === id),
        1,
      );
    }),
    removeSource: vi.fn((id: string) => {
      sources.delete(id);
    }),
    setPaintProperty: vi.fn((id: string, _name: string, value: number) => {
      paint.set(id, value);
    }),
  };
  return {
    map: map as never,
    mock: map,
    sources,
    paint,
    order: () => style.map((layer) => layer.id),
  };
}

const ZONED_STYLE = [
  { id: "basemap", type: "background" },
  { id: GEO_ZONE_FILL_LAYER_ID, type: "fill" },
  { id: GEO_ZONE_LINE_LAYER_ID, type: "line" },
  { id: "labels", type: "symbol" },
];

describe("syncGeoOverlays: tile overlays", () => {
  it("adds an active overlay with the frame's tiles, beneath the labels", () => {
    const { map, sources, order } = fakeMap([{ id: "labels", type: "symbol" }]);
    syncGeoOverlays(map, "p", [radar()], ["radar"], null);
    expect(sources.get(geoOverlaySourceId("radar"))?.tiles).toEqual([
      `${BASE_URL}/network/geo/overlays/p/radar/b/{z}/{x}/{y}.png`,
    ]);
    // Under the place names so they stay legible on top of the rain.
    expect(order()).toEqual([geoOverlayLayerId("radar"), "labels"]);
  });

  it("puts the overlay OVER the zones, not under them", () => {
    // The reported failure: a deployment filling 200-odd countries by a score
    // had precipitation painted over by a continent of translucent colour.
    // The overlay was on and its tiles were fetched, and the operator saw no
    // weather. An overlay is an observation of the world; a zone is a
    // statement about it, and the observation has to stay readable.
    const { map, order } = fakeMap(ZONED_STYLE);
    syncGeoOverlays(map, "p", [radar()], ["radar"], null);
    expect(order()).toEqual([
      "basemap",
      GEO_ZONE_FILL_LAYER_ID,
      GEO_ZONE_LINE_LAYER_ID,
      geoOverlayLayerId("radar"),
      "labels",
    ]);
  });

  it("appends at the top when nothing sits above the zones", () => {
    const { map, order } = fakeMap([
      { id: "labels", type: "symbol" },
      { id: GEO_ZONE_FILL_LAYER_ID, type: "fill" },
    ]);
    syncGeoOverlays(map, "p", [radar()], ["radar"], null);
    expect(order()).toEqual(["labels", GEO_ZONE_FILL_LAYER_ID, geoOverlayLayerId("radar")]);
  });

  it("swaps the tiles in place when the playhead moves to another frame", () => {
    const { map, mock, sources } = fakeMap(ZONED_STYLE);
    syncGeoOverlays(map, "p", [radar()], ["radar"], null);
    syncGeoOverlays(map, "p", [radar()], ["radar"], 1000);
    expect(sources.get(geoOverlaySourceId("radar"))?.tiles).toEqual([
      geoOverlayTileUrl("p", radar(), frames[0]!),
    ]);
    expect(mock.addSource).toHaveBeenCalledTimes(1);
  });

  it("takes an overlay off the map when it is switched off or has no frame", () => {
    const { map, sources, order } = fakeMap(ZONED_STYLE);
    syncGeoOverlays(map, "p", [radar()], ["radar"], null);
    syncGeoOverlays(map, "p", [radar()], [], null);
    expect(sources.size).toBe(0);
    expect(order()).toEqual(ZONED_STYLE.map((layer) => layer.id));
    syncGeoOverlays(map, "p", [radar()], ["radar"], 10);
    expect(sources.size).toBe(0);
  });
});

describe("syncGeoOverlays: project image overlays", () => {
  it("lays the image over its bounds at its own opacity", () => {
    const { map, sources, paint } = fakeMap(ZONED_STYLE);
    syncGeoOverlays(map, "p", [image()], ["noise"], null);
    const source = sources.get(geoOverlaySourceId("noise"));
    expect(source?.type).toBe("image");
    expect(source?.url).toBe(`${BASE_URL}/network/geo/overlays/p/noise/image/v1.png`);
    // Top-left, top-right, bottom-right, bottom-left.
    expect(source?.coordinates).toEqual([
      [-77.62, 37.08],
      [-77.58, 37.08],
      [-77.58, 37.05],
      [-77.62, 37.05],
    ]);
    expect(paint.get(geoOverlayLayerId("noise"))).toBe(0.6);
  });

  it("shows regardless of the replay instant: an image has no frames", () => {
    const { map, sources } = fakeMap(ZONED_STYLE);
    syncGeoOverlays(map, "p", [image()], ["noise"], 5);
    expect(sources.has(geoOverlaySourceId("noise"))).toBe(true);
  });

  it("swaps a replaced image in place and follows an opacity change", () => {
    const { map, mock, sources, paint } = fakeMap(ZONED_STYLE);
    syncGeoOverlays(map, "p", [image()], ["noise"], null);
    const replaced = image({
      image_url: "noise/image/v2.png",
      bounds: [-77.7, 37.0, -77.5, 37.1],
      opacity: 0.3,
    });
    syncGeoOverlays(map, "p", [replaced], ["noise"], null);
    const source = sources.get(geoOverlaySourceId("noise"));
    expect(source?.url).toBe(`${BASE_URL}/network/geo/overlays/p/noise/image/v2.png`);
    expect(source?.coordinates).toEqual(geoOverlayCorners(replaced.bounds));
    expect(mock.addSource).toHaveBeenCalledTimes(1);
    expect(paint.get(geoOverlayLayerId("noise"))).toBe(0.3);
  });

  it("paints a negative draw order under the zones, the rest over them", () => {
    const { map, order } = fakeMap(ZONED_STYLE);
    const hillshade = image({ id: "hillshade", draw_order: -5 });
    const flood = image({ id: "flood", draw_order: 20 });
    syncGeoOverlays(map, "p", [flood, image(), hillshade], ["noise", "flood", "hillshade"], null);
    expect(order()).toEqual([
      "basemap",
      geoOverlayLayerId("hillshade"),
      GEO_ZONE_FILL_LAYER_ID,
      GEO_ZONE_LINE_LAYER_ID,
      geoOverlayLayerId("noise"),
      geoOverlayLayerId("flood"),
      "labels",
    ]);
  });

  it("restacks when a draw order changes", () => {
    const { map, order } = fakeMap(ZONED_STYLE);
    syncGeoOverlays(map, "p", [image({ id: "a", draw_order: 1 }), image({ id: "b", draw_order: 2 })], ["a", "b"], null);
    syncGeoOverlays(map, "p", [image({ id: "a", draw_order: 3 }), image({ id: "b", draw_order: 2 })], ["a", "b"], null);
    expect(order().filter((id) => id.startsWith("lodge-geo-overlay-"))).toEqual([
      geoOverlayLayerId("b"),
      geoOverlayLayerId("a"),
    ]);
  });

  it("keeps each group on its side of zones that arrive after it", () => {
    const { map, mock, order } = fakeMap([
      { id: "basemap", type: "background" },
      { id: GEO_BUILDINGS_LAYER_ID, type: "fill-extrusion" },
      { id: "labels", type: "symbol" },
    ]);
    const hillshade = image({ id: "hillshade", draw_order: -1 });
    syncGeoOverlays(map, "p", [hillshade, image()], ["hillshade", "noise"], null);
    // The zone layer inserts itself beneath the buildings, which puts it over
    // the noise contours that asked to be drawn over the zones.
    mock.addLayer({ id: GEO_ZONE_FILL_LAYER_ID, type: "fill", paint: {} }, GEO_BUILDINGS_LAYER_ID);
    syncGeoOverlays(map, "p", [hillshade, image()], ["hillshade", "noise"], null);
    const zones = order().indexOf(GEO_ZONE_FILL_LAYER_ID);
    expect(order().indexOf(geoOverlayLayerId("hillshade"))).toBeLessThan(zones);
    expect(order().indexOf(geoOverlayLayerId("noise"))).toBeGreaterThan(zones);
    expect(order().indexOf(geoOverlayLayerId("noise"))).toBeLessThan(order().indexOf("labels"));
  });

  it("rebuilds the source when an overlay changes kind under the same id", () => {
    const { map, sources } = fakeMap(ZONED_STYLE);
    syncGeoOverlays(map, "p", [radar()], ["radar"], null);
    syncGeoOverlays(map, "p", [image({ id: "radar" })], ["radar"], null);
    expect(sources.get(geoOverlaySourceId("radar"))?.type).toBe("image");
  });

  it("drops a layer whose overlay left the catalogue", () => {
    const { map, sources, order } = fakeMap(ZONED_STYLE);
    syncGeoOverlays(map, "p", [image()], ["noise"], null);
    syncGeoOverlays(map, "p", [], ["noise"], null);
    expect(sources.size).toBe(0);
    expect(order()).toEqual(ZONED_STYLE.map((layer) => layer.id));
  });

  it("joins catalogue paths onto the pane's own project, which a published pane reads under", () => {
    const pane = "00000000-0000-0000-0000-000000000000";
    const { map, sources } = fakeMap(ZONED_STYLE);
    syncGeoOverlays(map, pane, [image(), radar()], ["noise", "radar"], null);
    expect(sources.get(geoOverlaySourceId("noise"))?.url).toBe(
      `${BASE_URL}/network/geo/overlays/${pane}/noise/image/v1.png`,
    );
    expect(sources.get(geoOverlaySourceId("radar"))?.tiles?.[0]).toMatch(
      new RegExp(`^${BASE_URL}/network/geo/overlays/${pane}/radar/[^/]+/\\{z\\}/\\{x\\}/\\{y\\}\\.png$`),
    );
  });
});
