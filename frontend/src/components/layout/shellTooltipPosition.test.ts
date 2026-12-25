import { describe, expect, it } from "vitest";

import { shellTooltipPosition } from "./shellTooltipPosition";

const viewport = { width: 1440, height: 900 };
const rect = (top: number, left: number, size = 36) => ({
  top,
  bottom: top + size,
  left,
  right: left + size,
  height: size,
});

describe("shellTooltipPosition", () => {
  it("puts a rail tooltip beside its icon, centred on it", () => {
    expect(shellTooltipPosition(rect(860, 17), "right", viewport)).toEqual({
      top: 878,
      left: 61,
      transform: "translateY(-50%)",
      maxWidth: 1371,
    });
  });

  it("opens below a trigger with room under it", () => {
    expect(shellTooltipPosition(rect(100, 40), "below", viewport)).toEqual({
      top: 140,
      left: 40,
      maxWidth: 1392,
    });
  });

  it("flips above a trigger near the bottom edge instead of running off screen", () => {
    expect(shellTooltipPosition(rect(860, 40), "below", viewport)).toEqual({
      bottom: 44,
      left: 40,
      maxWidth: 1392,
    });
  });

  it("anchors to the right edge for a trigger on the right half", () => {
    expect(shellTooltipPosition(rect(100, 1380), "below", viewport)).toMatchObject({
      top: 140,
      right: 24,
    });
  });
});
