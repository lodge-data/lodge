import { describe, expect, it } from "vitest";
import {
  formatAreaKm2,
  formatLengthKm,
  measureRing,
  ringPerimeterM,
  sphericalRingAreaM2,
} from "./measure";
import type { LngLat } from "./types";

/** One degree square straddling the equator: the reference case. */
const EQUATOR_DEGREE: LngLat[] = [
  [0, 0],
  [1, 0],
  [1, 1],
  [0, 1],
  [0, 0],
];

describe("sphericalRingAreaM2", () => {
  it("matches the known area of a one-degree square at the equator", () => {
    // 111.32 km x 110.57 km, ~12,308 km². Tolerance is 1%: the formula is
    // spherical, the reference figure is ellipsoidal.
    const km2 = sphericalRingAreaM2(EQUATOR_DEGREE) / 1_000_000;
    expect(km2).toBeGreaterThan(12_180);
    expect(km2).toBeLessThan(12_430);
  });

  it("shrinks the same degree square towards the pole", () => {
    const polar: LngLat[] = EQUATOR_DEGREE.map(([lon, lat]) => [lon, lat + 60]);
    expect(sphericalRingAreaM2(polar)).toBeLessThan(
      sphericalRingAreaM2(EQUATOR_DEGREE) * 0.55,
    );
  });

  it("is orientation independent", () => {
    const reversed = [...EQUATOR_DEGREE].reverse();
    expect(sphericalRingAreaM2(reversed)).toBeCloseTo(
      sphericalRingAreaM2(EQUATOR_DEGREE),
      3,
    );
  });

  it("is zero for a degenerate ring", () => {
    expect(sphericalRingAreaM2([[0, 0], [1, 1], [0, 0]])).toBe(0);
  });
});

describe("ringPerimeterM", () => {
  it("measures one degree of longitude at the equator as ~111.3 km", () => {
    const metres = ringPerimeterM([
      [0, 0],
      [1, 0],
    ]);
    expect(metres).toBeGreaterThan(111_000);
    expect(metres).toBeLessThan(111_700);
  });

  it("walks every segment of a closed ring", () => {
    expect(measureRing(EQUATOR_DEGREE).perimeterKm).toBeGreaterThan(440);
  });
});

describe("formatters", () => {
  it("steps down to square metres below a hectare", () => {
    expect(formatAreaKm2(0.001)).toBe("1000 m²");
    expect(formatAreaKm2(0.5)).toBe("0.50 km²");
    expect(formatAreaKm2(5)).toBe("5.0 km²");
    expect(formatAreaKm2(500)).toBe("500 km²");
  });

  it("renders an em dash for a value that is not a measurement", () => {
    expect(formatAreaKm2(Number.NaN)).toBe("—");
    expect(formatLengthKm(-1)).toBe("—");
  });

  it("steps down to metres below a kilometre", () => {
    expect(formatLengthKm(0.25)).toBe("250 m");
    expect(formatLengthKm(2.5)).toBe("2.5 km");
    expect(formatLengthKm(250)).toBe("250 km");
  });
});
