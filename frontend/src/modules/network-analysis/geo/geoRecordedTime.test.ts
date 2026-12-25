import { describe, expect, it } from "vitest";
import { recordedTimeDomain, recordedTrackDomain } from "./geoRecordedTime";
import type { GeoTrackScene } from "./geoTracks";

const scene: GeoTrackScene = {
  windowStartEpochSeconds: -3_000_000_000,
  windowEndEpochSeconds: 2_000_000_000,
  trails: [], suppliedPaths: [], fixes: [], states: [], incomplete: [], outOfRangePoints: 0,
};
const fix = {
  entityId: "asset", entityName: "Asset", entityType: "person",
  sourceKey: "source", position: [0, 0] as [number, number], epochSeconds: 100,
};

describe("recorded map time bounds", () => {
  it("ignores missing, invalid, and open-ended dates without adding now", () => {
    expect(recordedTimeDomain([null, undefined, NaN, Infinity, -Infinity, 1e20])).toBeNull();
    expect(recordedTimeDomain([200, null, -100, NaN, 125])).toEqual([-100, 200]);
    expect(recordedTimeDomain([0])).toEqual([0, 0]);
  });
  it("never mistakes the API query window or undated path for recorded history", () => {
    expect(recordedTrackDomain(scene)).toBeNull();
    expect(recordedTrackDomain(null)).toBeNull();
  });
  it("combines fix dates and both closed state bounds, retaining open starts", () => {
    expect(recordedTrackDomain({ ...scene, fixes: [fix], states: [
      { ...fix, epochSeconds: -200, validUntilEpochSeconds: null,
        latitudeObservationId: "lat1", longitudeObservationId: "lng1" },
      { ...fix, epochSeconds: 120, validUntilEpochSeconds: 800,
        latitudeObservationId: "lat2", longitudeObservationId: "lng2" },
    ] })).toEqual([-200, 800]);
  });
  it("includes observed trail endpoints and excludes future simulation geometry", () => {
    const trail = { ...fix, path: [[0, 0]] as [number, number][], timestamps: [0] };
    expect(recordedTrackDomain({ ...scene, trails: [
      { ...trail, provenance: "observed", epochSeconds: [100, 300] },
      { ...trail, provenance: "planned", epochSeconds: [1000, 9000] },
    ] })).toEqual([100, 300]);
  });
});
