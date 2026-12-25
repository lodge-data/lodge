/**
 * The density surface, now drawn by MapLibre.
 *
 * The behaviours worth pinning are the two that were silent when they broke:
 * the surface and the legend bar must be built from ONE ramp, or the bar
 * describes a scale the map is not using; and the sync must be idempotent in
 * both directions, because it runs from an effect that re-fires on every scene
 * change and MapLibre throws on adding a source that exists.
 */

import { describe, expect, it, vi } from "vitest";

import { SEQUENTIAL_RAMP } from "@lodge-labs/gpu-graph";
import {
  GEO_HEATMAP_CSS_GRADIENT,
  GEO_HEATMAP_LAYER_ID,
  GEO_HEATMAP_SOURCE_ID,
  heatmapColorRamp,
  heatmapFeatureCollection,
  syncGeoHeatmap,
} from "./geoHeatmapLayer";
import type { GeoScene } from "./geoScene";

function sceneOf(points: Array<{ lon: number; lat: number }>): GeoScene {
  const nodeCount = points.length;
  const nodePositions = new Float64Array(nodeCount * 3);
  points.forEach((point, index) => {
    nodePositions[index * 3] = point.lon;
    nodePositions[index * 3 + 1] = point.lat;
  });
  return {
    nodeCount,
    nodePositions,
    // No elevation, which is what a v7 artifact carries.
    nodeElevationKnown: new Uint8Array(0),
    elevationKnownCount: 0,
    nodeRadii: new Float32Array(nodeCount).fill(4),
    nodeMarkRadii: new Float32Array(nodeCount).fill(4),
    nodeDegree: new Uint8Array(nodeCount),
    nodeFillColors: new Uint8ClampedArray(nodeCount * 4),
    nodeLineColors: new Uint8ClampedArray(nodeCount * 4),
    nodeLineWidths: new Float32Array(nodeCount),
    nodeAttributes: { length: nodeCount, attributes: {} },
    visibleEdges: new Uint8Array(0),
    getNodeId: (index: number) => `node-${index}`,
    getNodeIndexById: () => undefined,
    getNodeLabel: (index: number) => `Node ${index}`,
    getNodeEntityType: () => "facility",
  } as unknown as GeoScene;
}

function fakeMap() {
  const sources = new Map<string, { setData: (value: unknown) => void }>();
  const layers = new Map<string, unknown>();
  return {
    sources,
    layers,
    isStyleLoaded: () => true,
    getSource: (id: string) => sources.get(id),
    getLayer: (id: string) => layers.get(id),
    getStyle: () => ({ layers: [{ id: "place-city", type: "symbol" }] }),
    addSource: vi.fn((id: string, spec: unknown) => {
      if (sources.has(id)) throw new Error(`source ${id} already exists`);
      sources.set(id, { setData: vi.fn(), ...(spec as object) } as never);
    }),
    addLayer: vi.fn((spec: { id: string }) => {
      if (layers.has(spec.id)) throw new Error(`layer ${spec.id} already exists`);
      layers.set(spec.id, spec);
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
  };
}

const CHICAGO = { lon: -87.6298, lat: 41.8781 };
const MILWAUKEE = { lon: -87.9065, lat: 43.0389 };

describe("heatmapColorRamp", () => {
  it("starts fully transparent, so empty ground is not tinted", () => {
    // Without a transparent stop at density 0 the ramp's first colour is
    // painted across the entire world and the map reads as one flat wash.
    const ramp = heatmapColorRamp();
    expect(ramp[3]).toBe(0);
    expect(ramp[4]).toBe("rgba(0,0,0,0)");
  });

  it("is the pane's shared sequential ramp, not a second scale", () => {
    const ramp = heatmapColorRamp();
    const [r, g, b] = SEQUENTIAL_RAMP[SEQUENTIAL_RAMP.length - 1];
    expect(ramp[ramp.length - 1]).toBe(`rgb(${r},${g},${b})`);
    expect(ramp[ramp.length - 2]).toBe(1);
  });

  it("builds the legend bar from the same ramp the surface draws", () => {
    // A bar built from its own copy of the colours is a bar that can drift.
    const [r, g, b] = SEQUENTIAL_RAMP[0];
    expect(GEO_HEATMAP_CSS_GRADIENT).toContain(`${r}`);
    expect(GEO_HEATMAP_CSS_GRADIENT).toContain(`${g}`);
    expect(GEO_HEATMAP_CSS_GRADIENT).toContain(`${b}`);
  });
});

describe("heatmapFeatureCollection", () => {
  it("carries the scene's own coordinates", () => {
    const data = heatmapFeatureCollection(sceneOf([CHICAGO, MILWAUKEE]));
    expect(data.features).toHaveLength(2);
    expect(data.features[0].geometry.coordinates).toEqual([
      CHICAGO.lon,
      CHICAGO.lat,
    ]);
  });
});

describe("syncGeoHeatmap", () => {
  it("adds the surface beneath the first symbol layer", () => {
    // Under the labels, so a dense metro does not bury the place name that
    // makes the density mean somewhere.
    const map = fakeMap();
    syncGeoHeatmap(map as never, sceneOf([CHICAGO]), true);
    expect(map.addSource).toHaveBeenCalledWith(
      GEO_HEATMAP_SOURCE_ID,
      expect.objectContaining({ type: "geojson" }),
    );
    expect(map.addLayer).toHaveBeenCalledWith(
      expect.objectContaining({ id: GEO_HEATMAP_LAYER_ID, type: "heatmap" }),
      "place-city",
    );
  });

  it("is idempotent, because it re-runs on every scene change", () => {
    // MapLibre throws on adding a source that exists. A second call must
    // update the data rather than re-add, or switching to heat mode and
    // panning once takes the whole pane down.
    const map = fakeMap();
    const scene = sceneOf([CHICAGO]);
    syncGeoHeatmap(map as never, scene, true);
    expect(() => syncGeoHeatmap(map as never, scene, true)).not.toThrow();
    expect(map.addSource).toHaveBeenCalledTimes(1);
    expect(map.addLayer).toHaveBeenCalledTimes(1);
    expect(map.moveLayer).toHaveBeenCalledWith(GEO_HEATMAP_LAYER_ID, "place-city");
  });

  it("removes cleanly when the mode is left, and stays removed", () => {
    // Removing a layer that is not there throws just as loudly as adding one
    // that is, and leaving the mode twice is an ordinary thing to do.
    const map = fakeMap();
    syncGeoHeatmap(map as never, sceneOf([CHICAGO]), true);
    syncGeoHeatmap(map as never, sceneOf([CHICAGO]), false);
    expect(map.layers.has(GEO_HEATMAP_LAYER_ID)).toBe(false);
    expect(map.sources.has(GEO_HEATMAP_SOURCE_ID)).toBe(false);
    expect(() =>
      syncGeoHeatmap(map as never, sceneOf([CHICAGO]), false),
    ).not.toThrow();
  });

  it("draws nothing rather than an empty surface when nothing is placed", () => {
    const map = fakeMap();
    syncGeoHeatmap(map as never, sceneOf([]), true);
    expect(map.addLayer).not.toHaveBeenCalled();
  });
});
