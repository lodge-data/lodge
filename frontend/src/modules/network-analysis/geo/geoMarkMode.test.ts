/**
 * When the map draws icons and when it goes back to dots.
 *
 * The failure these prevent is the one Mark conditioned the whole feature on:
 * icons that stay on past the point where they are legible or affordable turn
 * the map into a carpet of grey smudges, and every frame of it is texture
 * sampling the graph on top needs. The second failure is subtler -- a threshold
 * with no hysteresis swaps a whole deck layer back and forth on a camera parked
 * at the boundary, which re-uploads attributes every frame while looking
 * perfectly still.
 */

import { describe, expect, it } from "vitest";

import {
  geoMarkMode,
  geoIconRadiusPx,
  GEO_ICON_COUNT_BUDGET,
  GEO_ICON_COUNT_RELEASE,
  geoIconCountBudget,
  geoIconCountRelease,
  geoDotRadiusScale,
  GEO_DOT_MIN_SCALE,
  GEO_DOT_MIN_ZOOM,
  GEO_DOT_FULL_ZOOM,
} from "./geoMarkMode";

describe("geoMarkMode", () => {
  it("draws icons at site range with a legible number of them", () => {
    expect(
      geoMarkMode({ zoom: 15, iconCandidateCount: 40, current: "dots" }),
    ).toBe("icons");
  });

  it("keeps declared icons at regional range", () => {
    expect(
      geoMarkMode({ zoom: 8, iconCandidateCount: 10, current: "dots" }),
    ).toBe("icons");
  });

  it("draws icons once the view reaches metro scale", () => {
    expect(
      geoMarkMode({ zoom: 11, iconCandidateCount: 253, current: "dots" }),
    ).toBe("icons");
  });

  it("stays on dots when there are too many, however far in the camera is", () => {
    // The zoom guard alone would let a dense downtown draw thousands of
    // touching icons, which is less legible than the same field of dots.
    expect(
      geoMarkMode({
        zoom: 18,
        iconCandidateCount: GEO_ICON_COUNT_BUDGET + 1,
        current: "dots",
      }),
    ).toBe("dots");
  });

  it("does not swap modes for one node crossing the budget", () => {
    // Hysteresis, and the reason it is not a refinement: a pan that changes the
    // window by a single node would otherwise tear down one layer and upload
    // the other's attributes, every frame, while the map looks still.
    const justOver = GEO_ICON_COUNT_BUDGET + 1;
    expect(
      geoMarkMode({ zoom: 15, iconCandidateCount: justOver, current: "icons" }),
    ).toBe("icons");
    expect(
      geoMarkMode({ zoom: 15, iconCandidateCount: justOver, current: "dots" }),
    ).toBe("dots");
  });

  it("does eventually leave, rather than being sticky forever", () => {
    expect(
      geoMarkMode({
        zoom: 15,
        iconCandidateCount: GEO_ICON_COUNT_RELEASE + 1,
        current: "icons",
      }),
    ).toBe("dots");
  });

  it("holds its mode across the count boundary, so a hovering window cannot flap", () => {
    // The hysteresis lives on the COUNT now that zoom does not gate. A window
    // sitting between the two limits keeps whatever it is already drawing:
    // every flip tears down one layer and uploads the other's attributes, and a
    // pane parked on the boundary would do that on every frame while looking
    // perfectly still.
    const between = Math.round(
      (GEO_ICON_COUNT_BUDGET + GEO_ICON_COUNT_RELEASE) / 2,
    );
    expect(
      geoMarkMode({ zoom: 14, iconCandidateCount: between, current: "icons" }),
    ).toBe("icons");
    expect(
      geoMarkMode({ zoom: 14, iconCandidateCount: between, current: "dots" }),
    ).toBe("dots");
  });

  it("draws a national network's icons, because regional plates are small", () => {
    // 348 airports plus 27 centers: over the full-size budget, but the
    // continental view draws 14 px locators, not 24 px symbols.
    expect(
      geoMarkMode({ zoom: 3.5, iconCandidateCount: 375, current: "dots" }),
    ).toBe("icons");
  });

  it("sizes the budget to the plate drawn at this zoom", () => {
    // 7 px radius at regional zoom: a 14 px plate.
    expect(geoIconCountBudget(4)).toBe(940);
    expect(geoIconCountRelease(4)).toBe(1128);
    // 10 px radius: a 20 px plate.
    expect(geoIconCountBudget(9)).toBe(460);
    // Full-size plates keep the fixed floor, so site maps are unchanged.
    expect(geoIconCountBudget(11)).toBe(GEO_ICON_COUNT_BUDGET);
    expect(geoIconCountBudget(18)).toBe(GEO_ICON_COUNT_BUDGET);
    expect(geoIconCountRelease(18)).toBe(GEO_ICON_COUNT_RELEASE);
  });

  it("keeps the release looser than the entry at every zoom", () => {
    for (const zoom of [0, 4, 8, 9, 10, 11, 15, 22]) {
      expect(geoIconCountRelease(zoom)).toBeGreaterThan(
        geoIconCountBudget(zoom),
      );
    }
  });

  it("still falls back to dots past the regional budget", () => {
    expect(
      geoMarkMode({
        zoom: 4,
        iconCandidateCount: geoIconCountRelease(4) + 1,
        current: "icons",
      }),
    ).toBe("dots");
  });

  it("scales plates from regional locators to site-scale symbols", () => {
    expect(geoIconRadiusPx(6)).toBe(7);
    expect(geoIconRadiusPx(8)).toBe(7);
    expect(geoIconRadiusPx(9)).toBe(10);
    expect(geoIconRadiusPx(11)).toBe(16);
    expect(geoIconRadiusPx(18)).toBe(16);
  });

  it("draws dots when no type declares an icon, without consulting a threshold", () => {
    // The ordinary case for a project nobody has configured. It must not build
    // an atlas, so it must not reach the thresholds at all.
    expect(
      geoMarkMode({ zoom: 18, iconCandidateCount: 0, current: "icons" }),
    ).toBe("dots");
  });

  it("treats a camera with no opinion as dots", () => {
    // Same stance as ``fitPitch``: a NaN zoom must not select the more
    // expensive mark.
    expect(
      geoMarkMode({ zoom: Number.NaN, iconCandidateCount: 10, current: "icons" }),
    ).toBe("dots");
  });
});

describe("geoDotRadiusScale", () => {
  it("shrinks dots to the world-zoom floor and restores baked size by full zoom", () => {
    expect(geoDotRadiusScale(0)).toBeCloseTo(GEO_DOT_MIN_SCALE);
    expect(geoDotRadiusScale(GEO_DOT_MIN_ZOOM)).toBeCloseTo(GEO_DOT_MIN_SCALE);
    expect(geoDotRadiusScale(5)).toBeCloseTo(0.65);
    expect(geoDotRadiusScale(GEO_DOT_FULL_ZOOM)).toBe(1);
    expect(geoDotRadiusScale(14)).toBe(1);
    expect(geoDotRadiusScale(Number.NaN)).toBe(1);
  });
});
