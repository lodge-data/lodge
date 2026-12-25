import { describe, expect, it } from "vitest";
import { formatDuration, formatUntil } from "./objectLifecycleApi";

describe("formatDuration", () => {
  it("reads at the granularity a person thinks in", () => {
    expect(formatDuration(30)).toBe("under a minute");
    expect(formatDuration(60)).toBe("1 minute");
    expect(formatDuration(3600)).toBe("1 hour");
    expect(formatDuration(6 * 3600)).toBe("6 hours");
    // Under two days still reads better in hours: "36 hours" is a shift and a
    // half, "1 day" rounds away the half that matters.
    expect(formatDuration(36 * 3600)).toBe("36 hours");
    expect(formatDuration(3 * 86400)).toBe("3 days");
  });
});

describe("formatUntil", () => {
  const now = new Date("2026-08-09T12:00:00Z");

  it("says how far off a deadline is", () => {
    expect(formatUntil("2026-08-12T12:00:00Z", now)).toBe("in 3 days");
    expect(formatUntil("2026-08-09T18:00:00Z", now)).toBe("in 6 hours");
  });

  it("says a passed threshold is due rather than counting backwards", () => {
    // A dwell rule past its threshold has not failed; it fires on the next
    // sweep. "2 days ago" would read like something went wrong.
    expect(formatUntil("2026-08-07T12:00:00Z", now)).toBe("due now");
    expect(formatUntil("2026-08-09T12:00:00Z", now)).toBe("due now");
  });
});
