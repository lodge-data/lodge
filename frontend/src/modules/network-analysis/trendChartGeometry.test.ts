import { describe, expect, it } from "vitest";

import {
  monotoneAreaPath,
  monotoneLinePath,
  nearestTrendIndex,
  scaleTrend,
  trendChange,
} from "./trendChartGeometry";

const BOX = { width: 100, height: 40, padY: 4 };

describe("scaleTrend", () => {
  it("places the highest reading at the top padding and the lowest at the bottom", () => {
    const scaled = scaleTrend(
      [
        { t: 0, v: 10 },
        { t: 1, v: 30 },
        { t: 2, v: 20 },
      ],
      BOX,
    );
    expect(scaled?.ys[1]).toBe(4);
    expect(scaled?.ys[0]).toBe(36);
    expect(scaled?.xs).toEqual([0, 50, 100]);
    expect(scaled?.baselineY).toBe(36);
  });

  it("keeps a flat series on the middle line instead of dividing by zero", () => {
    const scaled = scaleTrend(
      [
        { t: 0, v: 5 },
        { t: 1, v: 5 },
      ],
      BOX,
    );
    expect(scaled?.ys).toEqual([20, 20]);
    expect(scaled?.ys.every(Number.isFinite)).toBe(true);
  });

  it("spaces readings evenly when their stamps are unusable", () => {
    const scaled = scaleTrend(
      [
        { t: Number.NaN, v: 1 },
        { t: Number.NaN, v: 2 },
        { t: Number.NaN, v: 3 },
      ],
      BOX,
    );
    expect(scaled?.xs).toEqual([0, 50, 100]);
  });

  it("declines a single reading, which is a dot pretending to be a direction", () => {
    expect(scaleTrend([{ t: 0, v: 1 }], BOX)).toBeNull();
  });
});

describe("monotone paths", () => {
  it("draws one cubic segment per interval and never overshoots a reading", () => {
    const xs = [0, 50, 100];
    const ys = [36, 4, 36];
    const path = monotoneLinePath(xs, ys);
    expect(path.startsWith("M0,36")).toBe(true);
    expect(path.match(/ C/g)).toHaveLength(2);
    // Every control point lies within the readings' vertical range: a peak
    // the data never reached is never drawn.
    const numbers = path.match(/-?\d+(\.\d+)?/g)!.map(Number);
    const yValues = numbers.filter((_, index) => index % 2 === 1);
    expect(Math.min(...yValues)).toBeGreaterThanOrEqual(4);
    expect(Math.max(...yValues)).toBeLessThanOrEqual(36);
  });

  it("closes the area down to the bottom edge", () => {
    const area = monotoneAreaPath([0, 100], [10, 20], 40);
    expect(area.endsWith("L100,40 L0,40 Z")).toBe(true);
  });
});

describe("hover and change", () => {
  it("finds the reading nearest the pointer", () => {
    expect(nearestTrendIndex([0, 50, 100], 60)).toBe(1);
    expect(nearestTrendIndex([0, 50, 100], 80)).toBe(2);
  });

  it("reports last minus first and the share of the first", () => {
    expect(
      trendChange([
        { t: 0, v: 50 },
        { t: 1, v: 55 },
      ]),
    ).toEqual({ delta: 5, pct: 10 });
    expect(
      trendChange([
        { t: 0, v: 0 },
        { t: 1, v: 5 },
      ]),
    ).toEqual({ delta: 5, pct: null });
  });
});
