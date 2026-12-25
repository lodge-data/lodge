import { describe, expect, it } from "vitest";

import { formatVideoDuration, formatVideoTimecode } from "./format";

describe("video timecodes", () => {
  it("keeps the hours place once a video passes an hour", () => {
    expect(formatVideoTimecode(83)).toBe("1:23");
    expect(formatVideoTimecode(5643)).toBe("1:34:03");
    expect(formatVideoTimecode(3600)).toBe("1:00:00");
  });

  it("floors negatives and rounds fractions", () => {
    expect(formatVideoTimecode(-5)).toBe("0:00");
    expect(formatVideoTimecode(62.6)).toBe("1:03");
  });

  it("falls back when a duration is unknown or unusable", () => {
    expect(formatVideoDuration(null, "—")).toBe("—");
    expect(formatVideoDuration(undefined, "—")).toBe("—");
    expect(formatVideoDuration(Number.NaN, "—")).toBe("—");
    expect(formatVideoDuration(0, "—")).toBe("0:00");
  });
});
