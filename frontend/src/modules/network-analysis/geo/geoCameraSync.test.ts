/**
 * The rule that stops the camera mirror from fighting itself.
 *
 * MapLibre reports a camera, the pane stores it, and the sync effect decides
 * whether to write it back. Get the tolerance wrong in one direction and every
 * drag writes its own output back into the map it came from; wrong in the other
 * and a camera move the operator made is swallowed and the map does not go
 * where they asked.
 */

import { describe, expect, it } from "vitest";
import type { MapViewState } from "@deck.gl/core";

import { readGeoCamera, sameGeoCamera } from "./geoCameraSync";

const CAMERA: MapViewState = {
  longitude: -89.4,
  latitude: 43.07,
  zoom: 14,
  pitch: 55,
  bearing: 30,
};

describe("sameGeoCamera", () => {
  it("treats a round trip through the map as the same camera", () => {
    // The write is never bit-identical to the read. Without a tolerance this
    // comparison fails on every frame of a drag and the effect jumps the map
    // back to the state the drag just produced.
    expect(
      sameGeoCamera(CAMERA, { ...CAMERA, latitude: CAMERA.latitude + 1e-12 }),
    ).toBe(true);
  });

  it("sees the smallest move an operator can actually make", () => {
    // A wheel notch is around a hundredth of a zoom level and the pitch slider
    // steps in degrees. Both are orders of magnitude above the tolerance.
    expect(sameGeoCamera(CAMERA, { ...CAMERA, zoom: CAMERA.zoom + 0.01 })).toBe(
      false,
    );
    expect(sameGeoCamera(CAMERA, { ...CAMERA, pitch: 56 })).toBe(false);
    expect(sameGeoCamera(CAMERA, { ...CAMERA, bearing: 31 })).toBe(false);
    expect(
      sameGeoCamera(CAMERA, { ...CAMERA, longitude: CAMERA.longitude + 1e-6 }),
    ).toBe(false);
  });

  it("is never the same camera before the map has reported one", () => {
    // Null means the map has not moved yet, and the pane's first view state --
    // the fit onto an artifact -- still has to reach it.
    expect(sameGeoCamera(null, CAMERA)).toBe(false);
    expect(sameGeoCamera(CAMERA, null)).toBe(false);
  });

  it("reads an absent pitch and bearing as zero rather than as different", () => {
    // The pane's default view state carries them; a restored snapshot may not,
    // and treating undefined as a change would jump the map on every restore.
    const flat: MapViewState = { longitude: 1, latitude: 2, zoom: 3 };
    expect(sameGeoCamera(flat, { ...flat, pitch: 0, bearing: 0 })).toBe(true);
  });
});

describe("readGeoCamera", () => {
  it("reads the four things the pane's viewport depends on", () => {
    expect(
      readGeoCamera({
        getCenter: () => ({ lng: -89.4, lat: 43.07 }),
        getZoom: () => 14,
        getPitch: () => 55,
        getBearing: () => 30,
      }),
    ).toEqual(CAMERA);
  });
});
