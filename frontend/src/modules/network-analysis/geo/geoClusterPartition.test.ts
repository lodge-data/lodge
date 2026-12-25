import { describe, expect, it } from "vitest";
import { buildGeoClusterIndex, geoClusterRows, geoClusterFrame } from "./geoClusters";
import type { GeoScene } from "./geoScene";

const world = { minLon: -180, minLat: -90, maxLon: 180, maxLat: 90 };
const scene = {
  nodeCount: 4,
  nodePositions: new Float64Array([0,0,0, 0.001,0,0, 0.002,0,0, 0.003,0,0]),
  nodeRadii: new Float32Array([6,6,6,0]),
  nodeMarkRadii: new Float32Array(4),
  getNodeId: (i: number) => String(i),
  getNodeEntityType: (i: number) => i === 2 ? "site" : "alert",
} as GeoScene;

describe("geographic cluster membership", () => {
  it.each([undefined, new Set([0,1,2,3])])("excludes drawn shapes at every zoom, including singletons (%s)", subset => {
    const rows = geoClusterRows(scene, new Set(["0"]), subset);
    const index = buildGeoClusterIndex(scene, rows);
    expect(geoClusterFrame(index, world, 0).clusteredCount).toBe(2);
    expect(geoClusterFrame(index, world, 20).singletonIndices).toEqual([1,2]);
  });

  it("keeps point-only records of the same type and restores a point when its shape leaves", () => {
    const subset = new Set([0,1,3]);
    expect(geoClusterRows(scene, new Set(["0"]), subset)).toEqual([1]);
    expect(geoClusterRows(scene, new Set(), subset)).toEqual([0,1]);
    expect(geoClusterRows(scene, new Set(), subset, t => t === "alert")).toEqual([]);
    expect(geoClusterRows(scene, new Set(), undefined, undefined, "alert")).toEqual([2]);
  });

  it("leaves no bubble when every eligible point has a shape", () => {
    const rows = geoClusterRows(scene, new Set(["0","1","2"]));
    expect(buildGeoClusterIndex(scene, rows)).toBeNull();
  });
});
