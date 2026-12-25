import { describe, expect, it } from "vitest";

import {
  spatialCameraAfterDisplayModeChange,
  spatialCameraForDisplayMode,
} from "./useSpatialPaneState";

const CAMERA = {
  position: [12, -8, 4] as [number, number, number],
  target: [0, 0, 1] as [number, number, number],
};

describe("spatialCameraForDisplayMode", () => {
  it("restores a camera only for the display mode that framed it", () => {
    expect(
      spatialCameraForDisplayMode(CAMERA, "reconstruction", "reconstruction"),
    ).toEqual(CAMERA);
    expect(
      spatialCameraForDisplayMode(CAMERA, "overlay", "reconstruction"),
    ).toBeNull();
  });

  it("invalidates legacy unscoped cameras instead of hiding a new scene", () => {
    expect(
      spatialCameraForDisplayMode(CAMERA, undefined, "reconstruction"),
    ).toBeNull();
  });
});

describe("spatialCameraAfterDisplayModeChange", () => {
  it("invalidates a camera when its scene scale changes", () => {
    expect(
      spatialCameraAfterDisplayModeChange(CAMERA, "overlay", "reconstruction"),
    ).toBeNull();
  });

  it("retains a camera when the display mode is unchanged", () => {
    expect(
      spatialCameraAfterDisplayModeChange(CAMERA, "reconstruction", "reconstruction"),
    ).toEqual(CAMERA);
  });
});
