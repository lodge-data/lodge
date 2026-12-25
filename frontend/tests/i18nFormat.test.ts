import { describe, expect, it } from "vitest";

import {
  formatBytes,
  formatCompactNumber,
  formatDateTime,
  formatDateTimeInZone,
  formatDuration,
  formatNumber,
  formatPercent,
  formatRelativeTime,
  getUserTimeZone,
} from "../src/lib/i18n/format";

const FROZEN_NOW = new Date("2026-05-02T12:00:00Z");

describe("formatBytes", () => {
  it("renders zero exactly", () => {
    expect(formatBytes(0)).toBe("0 B");
  });

  it("uses binary 1024 unit boundaries", () => {
    expect(formatBytes(1024, "en-US")).toBe("1.0 KB");
    expect(formatBytes(1024 * 1024, "en-US")).toBe("1.0 MB");
    expect(formatBytes(1024 * 1024 * 1024, "en-US")).toBe("1.0 GB");
  });

  it("renders integer for values >= 10 in a unit", () => {
    expect(formatBytes(15 * 1024, "en-US")).toBe("15 KB");
    expect(formatBytes(1500, "en-US")).toBe("1.5 KB");
  });

  it("uses locale-specific decimal separator", () => {
    expect(formatBytes(1500, "fr-FR")).toBe("1,5 KB");
  });

  it("handles negative byte counts", () => {
    expect(formatBytes(-2048, "en-US")).toBe("-2.0 KB");
  });

  it("returns fallback for null/undefined/NaN", () => {
    expect(formatBytes(null)).toBe("—");
    expect(formatBytes(undefined)).toBe("—");
    expect(formatBytes(Number.NaN)).toBe("—");
    expect(formatBytes(null, undefined, { fallback: "n/a" })).toBe("n/a");
  });

  it("clamps to PB at the high end", () => {
    expect(formatBytes(5 * 1024 ** 6, "en-US")).toMatch(/PB$/);
  });

  it("returns fallback for Infinity", () => {
    expect(formatBytes(Number.POSITIVE_INFINITY)).toBe("—");
    expect(formatBytes(Number.NEGATIVE_INFINITY)).toBe("—");
  });
});

describe("formatNumber", () => {
  it("formats with locale separators", () => {
    expect(formatNumber(1234567, "en-US")).toBe("1,234,567");
    expect(formatNumber(1234567, "fr-FR")).toMatch(/1.234.567/);
  });

  it("returns fallback for null/NaN", () => {
    expect(formatNumber(null)).toBe("—");
    expect(formatNumber(Number.NaN)).toBe("—");
  });
});

describe("formatDateTime", () => {
  it("renders date in locale", () => {
    const out = formatDateTime("2026-05-02T12:00:00Z", "en-US", {
      year: "numeric",
      month: "short",
      day: "2-digit",
      timeZone: "UTC",
    });
    expect(out).toMatch(/May 02, 2026/);
  });

  it("returns fallback for invalid input", () => {
    expect(formatDateTime(null)).toBe("—");
    expect(formatDateTime("not-a-date")).toBe("—");
    expect(formatDateTime(undefined, "en-US", { fallback: "n/a" })).toBe("n/a");
  });
});

describe("formatRelativeTime", () => {
  it("renders 'now' for sub-second deltas via numeric:auto", () => {
    expect(formatRelativeTime(FROZEN_NOW, "en-US", { now: FROZEN_NOW })).toBe(
      "now",
    );
  });

  it("returns past deltas in the largest fitting unit", () => {
    const fiveMinAgo = new Date(FROZEN_NOW.getTime() - 5 * 60_000);
    expect(
      formatRelativeTime(fiveMinAgo, "en-US", { now: FROZEN_NOW }),
    ).toMatch(/5 minutes ago/);

    const twoHoursAgo = new Date(FROZEN_NOW.getTime() - 2 * 3_600_000);
    expect(
      formatRelativeTime(twoHoursAgo, "en-US", { now: FROZEN_NOW }),
    ).toMatch(/2 hours ago/);

    const tenDaysAgo = new Date(FROZEN_NOW.getTime() - 10 * 86_400_000);
    expect(
      formatRelativeTime(tenDaysAgo, "en-US", { now: FROZEN_NOW }),
    ).toMatch(/10 days ago/);
  });

  it("returns future deltas with 'in' phrasing", () => {
    const inThreeMin = new Date(FROZEN_NOW.getTime() + 3 * 60_000);
    expect(
      formatRelativeTime(inThreeMin, "en-US", { now: FROZEN_NOW }),
    ).toMatch(/in 3 minutes/);
  });

  it("respects locale", () => {
    const oneDayAgo = new Date(FROZEN_NOW.getTime() - 86_400_000);
    const en = formatRelativeTime(oneDayAgo, "en-US", { now: FROZEN_NOW });
    const fr = formatRelativeTime(oneDayAgo, "fr-FR", { now: FROZEN_NOW });
    expect(en).toBe("yesterday");
    expect(fr).toBe("hier");
  });

  it("returns fallback for invalid input", () => {
    expect(formatRelativeTime(null, "en-US")).toBe("—");
    expect(formatRelativeTime("not-a-date", "en-US")).toBe("—");
    expect(formatRelativeTime(undefined, "en-US", { fallback: "never" })).toBe(
      "never",
    );
  });
});

describe("formatPercent", () => {
  it("treats input as a 0..1 ratio", () => {
    expect(formatPercent(0.85, "en-US")).toBe("85%");
    expect(formatPercent(0.005, "en-US", { maximumFractionDigits: 1 })).toBe(
      "0.5%",
    );
  });

  it("respects locale separators", () => {
    expect(formatPercent(0.345, "fr-FR", { maximumFractionDigits: 1 })).toBe(
      "34,5 %",
    );
  });

  it("returns fallback for null/NaN", () => {
    expect(formatPercent(null)).toBe("—");
    expect(formatPercent(Number.NaN)).toBe("—");
    expect(formatPercent(undefined, "en-US", { fallback: "—%" })).toBe("—%");
  });
});

describe("formatCompactNumber", () => {
  it("collapses thousands and millions", () => {
    expect(formatCompactNumber(1500, "en-US")).toBe("1.5K");
    expect(formatCompactNumber(2_300_000, "en-US")).toBe("2.3M");
  });

  it("renders small values plainly", () => {
    expect(formatCompactNumber(42, "en-US")).toBe("42");
  });

  it("returns fallback for null/NaN", () => {
    expect(formatCompactNumber(null)).toBe("—");
    expect(formatCompactNumber(Number.NaN)).toBe("—");
  });
});

describe("formatDuration", () => {
  it("renders sub-minute durations as seconds", () => {
    expect(formatDuration(0)).toBe("0s");
    expect(formatDuration(45)).toBe("45s");
  });

  it("renders multi-unit durations with two parts by default", () => {
    expect(formatDuration(90)).toBe("1m 30s");
    expect(formatDuration(3_660)).toBe("1h 1m");
    expect(formatDuration(86_400 + 3_600)).toBe("1d 1h");
  });

  it("respects parts=1", () => {
    expect(formatDuration(3_660, "en-US", { parts: 1 })).toBe("1h");
  });

  it("respects largestUnit", () => {
    expect(
      formatDuration(86_400, "en-US", { largestUnit: "hour", parts: 1 }),
    ).toBe("24h");
  });

  it("collapses values larger than largestUnit", () => {
    expect(
      formatDuration(2 * 86_400, "en-US", { largestUnit: "hour", parts: 1 }),
    ).toBe("48h");
  });

  it("handles parts=3 across day/hour/minute", () => {
    expect(
      formatDuration(86_400 + 7 * 3600 + 30 * 60, "en-US", { parts: 3 }),
    ).toBe("1d 7h 30m");
  });

  it("treats negative seconds as elapsed magnitude", () => {
    expect(formatDuration(-90)).toBe("1m 30s");
  });

  it("returns fallback for null/NaN", () => {
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(Number.NaN)).toBe("—");
  });
});

describe("formatDateTimeInZone", () => {
  it("formats a known instant in the requested timezone", () => {
    const out = formatDateTimeInZone(
      "2026-05-02T12:00:00Z",
      "en-US",
      "America/New_York",
      { hour: "2-digit", minute: "2-digit", hour12: false },
    );
    // 12:00 UTC = 08:00 EDT in May (DST)
    expect(out).toBe("08:00");
  });

  it("returns fallback for invalid input", () => {
    expect(formatDateTimeInZone(null, "en-US", "UTC")).toBe("—");
    expect(
      formatDateTimeInZone("not-a-date", "en-US", "UTC", { fallback: "—" }),
    ).toBe("—");
  });
});

describe("getUserTimeZone", () => {
  it("returns a non-empty IANA-like string", () => {
    const tz = getUserTimeZone();
    expect(typeof tz).toBe("string");
    expect(tz.length).toBeGreaterThan(0);
  });
});
