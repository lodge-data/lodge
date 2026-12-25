/**
 * Putting the marks on the ground.
 *
 * DEM elevation must remain in deck's absolute altitude contract; analytical
 * marks then receive a small clearance above it. NaN in a position buffer
 * silently drops a mark, which is indistinguishable from absent data.
 */

import { describe, expect, it } from "vitest";

import {
  geoElevationModelMatrix,
  splitGeoElevation,
  writeGeoElevations,
  sampleTerrainElevation,
} from "./geoElevation";

describe("geoElevationModelMatrix", () => {
  it("does not double-correct absolute DEM elevation at Golden", () => {
    expect(geoElevationModelMatrix(1729.57)).toEqual([
      1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1,
    ]);
  });

  it("never translates longitude, latitude, or altitude", () => {
    const matrix = geoElevationModelMatrix(100);
    expect(matrix[14]).toBe(0);
    expect(matrix[11]).toBe(0);
    expect(matrix[3]).toBe(0);
    expect(matrix[12]).toBe(0);
    expect(matrix[13]).toBe(0);
  });

  it("is the identity at a zero or unknown plane", () => {
    // A map with no terrain reports no elevation. The identity keeps the layer
    // on the path it took before this existed rather than inventing a shift.
    expect(geoElevationModelMatrix(0)[14]).toBe(0);
    expect(geoElevationModelMatrix(Number.NaN)[14]).toBe(0);
  });
});

describe("splitGeoElevation", () => {
  it("separates the nodes that have an elevation from the ones that do not", () => {
    const split = splitGeoElevation(
      Float32Array.from([1600, Number.NaN, 1720]),
      3,
    );
    expect([...split.known]).toEqual([1, 0, 1]);
    expect(split.knownCount).toBe(2);
    expect(split.unknownCount).toBe(1);
  });

  it("reads an ALL-NaN array as no elevation anywhere", () => {
    // The common case after the format bump, and the one that could slip
    // through: there are no v7 artifacts left once the token invalidates the
    // warm ones, so "unknown" arrives as a PRESENT array full of NaN rather
    // than as an absent one. A reader that treated absence as the only
    // unknown would call every node known-at-NaN and put the whole map at an
    // altitude of not-a-number.
    const split = splitGeoElevation(
      Float32Array.from([Number.NaN, Number.NaN, Number.NaN]),
      3,
    );
    expect(split.knownCount).toBe(0);
    expect(split.unknownCount).toBe(3);
    expect([...split.known]).toEqual([0, 0, 0]);
  });

  it("reads an absent array as no elevation anywhere", () => {
    // A v7 artifact, or a projection built before the elevation pass ran. It
    // draws exactly the map that shipped yesterday rather than putting every
    // facility at sea level.
    const split = splitGeoElevation(new Float32Array(0), 4);
    expect(split.knownCount).toBe(0);
    expect(split.unknownCount).toBe(4);
  });

  it("reads a SHORT array as unknown past its end, rather than reading past it", () => {
    const split = splitGeoElevation(Float32Array.from([1600]), 3);
    expect([...split.known]).toEqual([1, 0, 0]);
    expect(split.unknownCount).toBe(2);
  });

  it("treats a real zero as known, because sea level is a real elevation", () => {
    // The distinction the whole NaN convention exists to keep: a facility on
    // the coast is at 0 m and must be drawn there, not treated as unplaceable.
    const split = splitGeoElevation(Float32Array.from([0]), 1);
    expect(split.knownCount).toBe(1);
  });

  it("treats an infinity as unknown rather than drawing at infinity", () => {
    expect(
      splitGeoElevation(Float32Array.from([Number.POSITIVE_INFINITY]), 1)
        .knownCount,
    ).toBe(0);
  });
});

describe("writeGeoElevations", () => {
  it("writes each mark at its sampled ground elevation", () => {
    // Absolute in the BUFFER on purpose: the per-camera correction is the
    // matrix, so this array never has to be rebuilt when the camera moves.
    const positions = new Float64Array(6);
    writeGeoElevations(positions, Float32Array.from([1600, 1720]), 2);
    expect(positions[2]).toBe(1600);
    expect(positions[5]).toBe(1720);
  });

  it("never writes NaN, which would silently drop the mark", () => {
    // NaN propagates through the projection and the mark is not drawn at all
    // -- indistinguishable from an entity that is not in the data, which is
    // the one failure this pane may not produce.
    const positions = new Float64Array(3);
    writeGeoElevations(positions, Float32Array.from([Number.NaN]), 1);
    expect(positions[2]).toBe(0);
  });

  it("keeps every known elevation when another mark is unsampled", () => {
    const positions = new Float64Array(9);
    writeGeoElevations(
      positions,
      Float32Array.from([1600, Number.NaN, 1720]),
      3,
    );
    expect([positions[2], positions[5], positions[8]]).toEqual([
      1600,
      0,
      1720,
    ]);
  });

  it("leaves longitude and latitude alone", () => {
    const positions = Float64Array.from([-105.27, 40.02, 0]);
    writeGeoElevations(positions, Float32Array.from([1600]), 1);
    expect(positions[0]).toBe(-105.27);
    expect(positions[1]).toBe(40.02);
  });

  it("writes nothing at all for an artifact with no elevation array", () => {
    const positions = Float64Array.from([-105.27, 40.02, 0]);
    writeGeoElevations(positions, new Float32Array(0), 1);
    expect(positions[2]).toBe(0);
  });
});

describe("sampleTerrainElevation", () => {
  it("answers a DEM range error as a missing sample, not a crash", () => {
    const reader = {
      queryTerrainElevation: () => {
        throw new RangeError(
          "Out of range source coordinates for DEM data. x: -71, y: -22",
        );
      },
    };
    expect(sampleTerrainElevation(reader, [-89.4, 43.07])).toBeNull();
  });

  it("lets any other failure propagate", () => {
    const reader = {
      queryTerrainElevation: () => {
        throw new TypeError("queryTerrainElevation is not a function");
      },
    };
    expect(() => sampleTerrainElevation(reader, [0, 0])).toThrow(TypeError);
  });

  it("passes a finite sample through and drops the rest", () => {
    expect(
      sampleTerrainElevation({ queryTerrainElevation: () => 261.5 }, [0, 0]),
    ).toBe(261.5);
    expect(
      sampleTerrainElevation({ queryTerrainElevation: () => Number.NaN }, [0, 0]),
    ).toBeNull();
    expect(sampleTerrainElevation(null, [0, 0])).toBeNull();
  });
});

