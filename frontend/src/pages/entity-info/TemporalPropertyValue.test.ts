import { describe, expect, it } from "vitest";

import { isRecordedStart } from "./propertySchema";

describe("isRecordedStart", () => {
  const points = [
    { value: "Coach", valid_from: "2024-01-01T00:00:00Z", valid_to: null, timestamp: "2026-09-01T00:00:00Z" },
    { value: "Roofing", valid_from: null, valid_to: null, timestamp: "2026-09-21T00:30:00Z" },
  ];

  it("reads an instant recorded as a start date as a start", () => {
    expect(isRecordedStart(points, "2024-01-01T00:00:00+00:00")).toBe(true);
  });

  it("never turns the day a value was observed into an invented start", () => {
    expect(isRecordedStart(points, "2026-09-21T00:30:00Z")).toBe(false);
  });
});
