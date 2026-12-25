import { describe, expect, it } from "vitest";

import {
  clampPitch,
  fitPitch,
  geoArtifactFitKey,
  geoFitCamera,
  isBearingNorth,
  normalizeBearing,
  FLAT_ZOOM,
  MAX_PITCH,
  PITCHED_ZOOM,
  WORKING_PITCH,
} from "./geoCamera";

describe("fitPitch", () => {
  it("keeps a continental frame flat", () => {
    expect(fitPitch(0)).toBe(0);
    expect(fitPitch(1)).toBe(0);
    expect(fitPitch(FLAT_ZOOM)).toBe(0);
  });

  it("reaches the working pitch at the working zoom", () => {
    expect(fitPitch(PITCHED_ZOOM)).toBeCloseTo(WORKING_PITCH, 6);
  });

  it("ramps monotonically between flat and working range", () => {
    let previous = -1;
    for (let zoom = FLAT_ZOOM; zoom <= PITCHED_ZOOM; zoom += 0.5) {
      const pitch = fitPitch(zoom);
      expect(pitch).toBeGreaterThanOrEqual(previous);
      previous = pitch;
    }
  });

  it("holds the working pitch from the working zoom inward", () => {
    // Deliberately flat past PITCHED_ZOOM rather than easing on. The fit's own
    // ceiling is two levels short of the camera's, so a further ramp moved the
    // camera by under half a degree across everything reachable -- and its
    // denominator
    // divided a zoom by a pitch in degrees, which read as intent and was a
    // unit coincidence.
    expect(fitPitch(PITCHED_ZOOM)).toBe(WORKING_PITCH);
    expect(fitPitch(16)).toBe(WORKING_PITCH);
    expect(fitPitch(18)).toBe(WORKING_PITCH);
    expect(fitPitch(1000)).toBe(WORKING_PITCH);
  });

  it("stays below the controller ceiling everywhere", () => {
    for (let zoom = 0; zoom <= 24; zoom += 0.25) {
      expect(fitPitch(zoom)).toBeLessThan(MAX_PITCH);
    }
  });

  it("treats a camera with no opinion as flat", () => {
    expect(fitPitch(Number.NaN)).toBe(0);
    expect(fitPitch(Number.POSITIVE_INFINITY)).toBe(0);
  });
});

describe("normalizeBearing", () => {
  it("folds accumulated rotation back into a single turn", () => {
    expect(normalizeBearing(0)).toBe(0);
    expect(normalizeBearing(360)).toBe(0);
    expect(normalizeBearing(720)).toBe(0);
    expect(normalizeBearing(-360)).toBe(0);
    expect(normalizeBearing(450)).toBe(90);
    expect(normalizeBearing(-90)).toBe(-90);
  });

  it("prefers the positive heading at the fold so the control cannot flicker", () => {
    expect(normalizeBearing(180)).toBe(180);
    expect(normalizeBearing(-180)).toBe(180);
  });

  it("treats a missing bearing as north", () => {
    expect(normalizeBearing(Number.NaN)).toBe(0);
  });
});

describe("isBearingNorth", () => {
  it("tolerates the drift deck leaves after a rotate gesture", () => {
    expect(isBearingNorth(0)).toBe(true);
    expect(isBearingNorth(0.2)).toBe(true);
    expect(isBearingNorth(-0.2)).toBe(true);
    expect(isBearingNorth(1)).toBe(false);
  });

  it("reads a full turn as north rather than as rotated", () => {
    expect(isBearingNorth(720)).toBe(true);
  });
});

describe("geoFitCamera", () => {
  const size = { width: 900, height: 700 };
  const around = (span: number) => ({
    minLon: -88.4 - span,
    minLat: 44.2 - span,
    maxLon: -88.4 + span,
    maxLat: 44.2 + span,
  });

  it("tilts a site and leaves a continent flat", () => {
    // One answer, not two: the tilt is a consequence of the range, so the fit
    // that decides the range is what decides the tilt.
    expect(geoFitCamera(around(40), size).pitch).toBe(0);
    expect(geoFitCamera(around(0.002), size, { maxZoom: 16 }).pitch).toBe(
      WORKING_PITCH,
    );
  });

  it("agrees with fitPitch at whatever zoom it chose", () => {
    const fitted = geoFitCamera(around(0.4), size, { maxZoom: 16 });
    expect(fitted.pitch).toBe(fitPitch(fitted.zoom));
  });

  it("carries no bearing at all, so a caller's spread preserves the heading", () => {
    // The absence IS the policy. Rotation is a deliberate act -- lining the
    // map up with a runway or a plant axis -- and a fit that returned a
    // bearing would undo it every time a window loaded.
    expect(geoFitCamera(around(1), size)).not.toHaveProperty("bearing");
  });
});

describe("clampPitch", () => {
  it("holds the pane's drawable range", () => {
    expect(clampPitch(-10)).toBe(0);
    expect(clampPitch(30)).toBe(30);
    expect(clampPitch(90)).toBe(MAX_PITCH);
    expect(clampPitch(Number.NaN)).toBe(0);
  });
});

describe("geoArtifactFitKey", () => {
  it("frames once per project and again only on an explicit refit", () => {
    const first = geoArtifactFitKey("project-a", 0);
    expect(geoArtifactFitKey("project-a", 0)).toBe(first);
    expect(geoArtifactFitKey("project-a", 1)).not.toBe(first);
    expect(geoArtifactFitKey("project-b", 0)).not.toBe(first);
  });
});
