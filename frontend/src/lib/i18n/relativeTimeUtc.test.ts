import { describe, expect, it } from "vitest";

import { formatRelativeTime } from "./format";

describe("formatRelativeTime offsetless timestamps", () => {
  it("treats an offsetless ISO datetime as UTC, not local time", () => {
    // Naive-UTC serialization from the backend: without normalization a
    // viewer west of UTC saw a just-started run as "in N hours".
    const nowUtc = new Date("2026-08-30T19:30:00Z");
    const result = formatRelativeTime("2026-08-30T19:28:13", "en", {
      now: nowUtc,
    });
    expect(result).toBe("2 minutes ago");
  });

  it("leaves offset-carrying strings untouched", () => {
    const nowUtc = new Date("2026-08-30T19:30:00Z");
    expect(
      formatRelativeTime("2026-08-30T19:28:13Z", "en", { now: nowUtc }),
    ).toBe("2 minutes ago");
    expect(
      formatRelativeTime("2026-08-30T14:28:13-05:00", "en", { now: nowUtc }),
    ).toBe("2 minutes ago");
  });
});
