import { afterEach, describe, expect, it, vi } from "vitest";
import { MapboxOverlay } from "@deck.gl/mapbox";
import { Map as MapLibreMap } from "maplibre-gl";
import { GeoDeckMap } from "./geoDeckMap";

describe("MapLibre terrain / deck.gl integration", () => {
  afterEach(() => vi.restoreAllMocks());

  it("clears old terrain before replacing its style and tolerates another pending swap", () => {
    const calls: string[] = [];
    let terrain: object | null = {};
    const map = Object.assign(Object.create(GeoDeckMap.prototype), {
      getTerrain: () => terrain,
      setTerrain: () => { calls.push("clear terrain"); terrain = null; },
    });
    vi.spyOn(MapLibreMap.prototype, "setStyle").mockImplementation(function (this: MapLibreMap) {
      calls.push("replace style");
      return this;
    });
    const style = { version: 8, sources: {}, layers: [] } as const;
    map.setStyle(style, { diff: false });
    map.setStyle(style, { diff: false });
    expect(calls).toEqual(["clear terrain", "replace style", "replace style"]);
  });

  it("updates the real overlay camera through terrain, pan and terrain removal", () => {
    const setProps = vi.fn();
    let elevation = 4200;
    let terrain: object | null = {};
    let longitude = 7;
    const map = Object.assign(Object.create(GeoDeckMap.prototype), {
      getCameraTargetElevation: () => elevation,
      getTerrain: () => terrain,
      getProjection: () => ({ type: "mercator" }),
      getCenter: () => ({ lng: longitude, lat: 46 }),
      getZoom: () => 12,
      getPitch: () => 65,
      getBearing: () => 0,
      getPadding: () => ({ top: 0, bottom: 0, left: 0, right: 0 }),
      getRenderWorldCopies: () => true,
    });
    const overlay = new MapboxOverlay({ interleaved: false });
    // Exercise deck.gl's actual render callback without creating a GPU device.
    // The dependency's terrain-camera lookup is the compatibility boundary.
    const render = Object.assign(overlay, {
      _map: map,
      _deck: { setProps, redraw: vi.fn() },
    }) as unknown as { _updateViewState: () => void };
    render._updateViewState();
    expect(setProps).toHaveBeenCalledWith(expect.objectContaining({
      viewState: expect.objectContaining({ position: [0, 0, 4200], longitude: 7 }),
    }));
    elevation = 3100;
    longitude = 8;
    render._updateViewState();
    expect(setProps).toHaveBeenLastCalledWith(expect.objectContaining({
      viewState: expect.objectContaining({ position: [0, 0, 3100], longitude: 8 }),
    }));
    terrain = null;
    render._updateViewState();
    expect(setProps.mock.lastCall?.[0].viewState.position).toBeUndefined();
  });
});
