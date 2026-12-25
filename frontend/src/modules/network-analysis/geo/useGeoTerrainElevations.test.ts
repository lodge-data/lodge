import { describe, expect, it, vi } from "vitest";

import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import {
  groundHeightAt,
  runTerrainPasses,
  sampleTerrainElevationsStep,
  type TerrainPassMap,
} from "./useGeoTerrainElevations";

function graph(): PackedNetworkBinaryGraph {
  return {
    nodeCount: 3,
    arrays: {
      nodeX: Float32Array.from([-105, -104, -103]),
      nodeY: Float32Array.from([39, 40, 41]),
      nodeXLow: new Float32Array(3),
      nodeYLow: new Float32Array(3),
      nodeZ: Float32Array.from([1700, Number.NaN, Number.NaN]),
    },
  } as PackedNetworkBinaryGraph;
}

const WORLD = { minLon: -180, minLat: -90, maxLon: 180, maxLat: 90 };

describe("sampleTerrainElevationsStep", () => {
  it("takes the drawn mesh over the server height and leaves unanswered nodes alone", () => {
    // The server said 1700 at node 0; the mesh under the camera says 1712.
    // The mesh is what is on screen, so the mesh wins.
    const queryTerrainElevation = vi
      .fn()
      .mockReturnValueOnce(1712)
      .mockReturnValueOnce(1800)
      .mockReturnValueOnce(null);
    const heights = Float32Array.from([1700, Number.NaN, Number.NaN]);
    const step = sampleTerrainElevationsStep(
      { reader: { queryTerrainElevation }, terrain: true },
      graph(),
      heights,
      0,
      WORLD,
    );

    expect(queryTerrainElevation).toHaveBeenCalledTimes(3);
    expect(Array.from(step.heights)).toEqual([1712, 1800, Number.NaN]);
    expect(step.changed).toBe(true);
    expect(step.nextCursor).toBe(0);
  });

  it("reports no change when every sample matches what is drawn", () => {
    const queryTerrainElevation = vi
      .fn()
      .mockReturnValueOnce(1712.1)
      .mockReturnValueOnce(1800)
      .mockReturnValueOnce(null);
    const step = sampleTerrainElevationsStep(
      { reader: { queryTerrainElevation }, terrain: true },
      graph(),
      Float32Array.from([1712, 1800, Number.NaN]),
      0,
      WORLD,
    );
    expect(step.changed).toBe(false);
  });

  it("asks only about nodes in view", () => {
    const queryTerrainElevation = vi.fn(() => 5);
    sampleTerrainElevationsStep(
      { reader: { queryTerrainElevation }, terrain: true },
      graph(),
      Float32Array.from([Number.NaN, Number.NaN, Number.NaN]),
      0,
      { minLon: -104.5, minLat: 39.5, maxLon: -103.5, maxLat: 40.5 },
    );
    expect(queryTerrainElevation).toHaveBeenCalledTimes(1);
    expect(queryTerrainElevation).toHaveBeenCalledWith([-104, 40]);
  });

  it("yields slow terrain sampling and resumes at the first unprocessed row", () => {
    const clock = vi.spyOn(performance, "now").mockReturnValueOnce(0).mockReturnValue(8);
    try {
      const input = graph();
      const ground = { terrain: true, reader: { queryTerrainElevation: () => 1 } };
      const heights = new Float32Array(32);
      const step = sampleTerrainElevationsStep(ground, { ...input, nodeCount: 32 }, heights, 0, WORLD, 32);
      expect(step.nextCursor).toBe(16);
      expect(sampleTerrainElevationsStep(ground, { ...input, nodeCount: 32 }, heights, step.nextCursor, WORLD, 32).nextCursor).toBe(0);
    } finally {
      clock.mockRestore();
    }
  });

  it("walks a large window in bounded steps and says where to resume", () => {
    const queryTerrainElevation = vi.fn(() => 5);
    const heights = Float32Array.from([Number.NaN, Number.NaN, Number.NaN]);
    const ground = { reader: { queryTerrainElevation }, terrain: true };
    const first = sampleTerrainElevationsStep(ground, graph(), heights, 0, WORLD, 2);
    expect(queryTerrainElevation).toHaveBeenCalledTimes(2);
    expect(first.nextCursor).toBe(2);
    const second = sampleTerrainElevationsStep(ground, graph(), heights, first.nextCursor, WORLD, 2);
    expect(queryTerrainElevation).toHaveBeenCalledTimes(3);
    expect(second.nextCursor).toBe(0);
    expect(Array.from(heights)).toEqual([5, 5, 5]);
  });

  it("puts every mark on the ground when the map draws flat", () => {
    // No terrain means the ground is at zero everywhere; a DEM height would
    // float the mark above a flat map at pitch.
    const queryTerrainElevation = vi.fn();
    const ground = { reader: { queryTerrainElevation }, terrain: false };
    expect(groundHeightAt(ground, [-105, 39])).toBe(0);
    const step = sampleTerrainElevationsStep(
      ground,
      graph(),
      Float32Array.from([1700, Number.NaN, Number.NaN]),
      0,
      WORLD,
    );
    expect(queryTerrainElevation).not.toHaveBeenCalled();
    expect(Array.from(step.heights)).toEqual([0, 0, 0]);
  });
});

describe("runTerrainPasses", () => {
  function fakeMap(loaded: boolean, elevation: () => number) {
    const handlers: Array<() => void> = [];
    const map: TerrainPassMap = {
      on: (_event, handler) => handlers.push(handler),
      off: (_event, handler) => {
        handlers.splice(handlers.indexOf(handler), 1);
      },
      loaded: () => loaded,
      getTerrain: () => ({ source: "dem" }),
      queryTerrainElevation: () => elevation(),
    };
    return { map, idle: () => handlers.slice().forEach((h) => h()) };
  }

  it("does not sample a map that is still loading its tiles", () => {
    // Before the tiles arrive MapLibre reports 0, which would be written as a
    // real height and, matching a server 0 within tolerance, never revisited.
    const { map } = fakeMap(false, () => 0);
    const onPass = vi.fn();
    const stop = runTerrainPasses(map, graph(), () => WORLD, onPass);
    expect(onPass).not.toHaveBeenCalled();
    stop();
  });

  it("samples once the map settles, and again on every settle", () => {
    const { map, idle } = fakeMap(false, () => 1608);
    const onPass = vi.fn();
    const stop = runTerrainPasses(map, graph(), () => WORLD, onPass);
    idle();
    expect(onPass).toHaveBeenCalledTimes(1);
    expect(Array.from(onPass.mock.calls[0][0] as Float32Array)).toEqual([1608, 1608, 1608]);
    // The ground settled again but nothing moved: bubbles may ask again, the
    // scene need not rebuild.
    idle();
    expect(onPass).toHaveBeenCalledTimes(2);
    expect(onPass.mock.calls[1][0]).toBeNull();
    stop();
  });

  it("samples immediately when the map is already settled", () => {
    const { map } = fakeMap(true, () => 300);
    const onPass = vi.fn();
    const stop = runTerrainPasses(map, graph(), () => WORLD, onPass);
    expect(onPass).toHaveBeenCalledTimes(1);
    stop();
  });

  it("restarts a walk that a new settle interrupts", () => {
    vi.useFakeTimers();
    try {
      // Two chunks' worth of nodes, so the pass yields between them.
      const count = 4_001;
      const big = {
        nodeCount: count,
        arrays: {
          nodeX: new Float32Array(count).fill(-105),
          nodeY: new Float32Array(count).fill(39),
          nodeXLow: new Float32Array(count),
          nodeYLow: new Float32Array(count),
          nodeZ: new Float32Array(count).fill(Number.NaN),
        },
      } as PackedNetworkBinaryGraph;
      let elevation = 0;
      const { map, idle } = fakeMap(false, () => elevation);
      const onPass = vi.fn();
      const stop = runTerrainPasses(map, big, () => WORLD, onPass);
      idle();
      expect(onPass).not.toHaveBeenCalled();
      // The camera settles again mid-walk and the tiles now say 1600. The
      // walk starts over instead of finishing the old view's tail.
      elevation = 1600;
      idle();
      vi.runAllTimers();
      expect(onPass).toHaveBeenCalledTimes(1);
      const heights = onPass.mock.calls[0][0] as Float32Array;
      expect(heights[0]).toBe(1600);
      expect(heights[count - 1]).toBe(1600);
      stop();
    } finally {
      vi.useRealTimers();
    }
  });

  it("stops listening when torn down", () => {
    const { map, idle } = fakeMap(false, () => 300);
    const onPass = vi.fn();
    runTerrainPasses(map, graph(), () => WORLD, onPass)();
    idle();
    expect(onPass).not.toHaveBeenCalled();
  });
});
