import { describe, expect, it } from "vitest";

import { formatDuration, formatMicroUsd, progressPercent } from "./format";

describe("model formatting", () => {
  it("preserves sub-dollar cost precision", () => {
    expect(formatMicroUsd(125_000)).toContain("0.125");
    expect(formatMicroUsd(null)).toBe("Pending");
  });

  it("formats bounded runtime", () => {
    expect(formatDuration(1800)).toBe("30 min");
    expect(formatDuration(5400)).toBe("1.5 hr");
  });

  it("normalizes fractional and percentage progress", () => {
    expect(progressPercent({ percent: 0.25 })).toBe(25);
    expect(progressPercent({ percentage: 125 })).toBe(100);
    expect(progressPercent({})).toBeNull();
  });
});
