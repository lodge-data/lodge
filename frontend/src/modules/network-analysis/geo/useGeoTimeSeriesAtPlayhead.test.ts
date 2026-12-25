import { describe, expect, it } from "vitest";

import { parsePlayheadValues, playheadIsPast } from "./useGeoTimeSeriesAtPlayhead";

describe("useGeoTimeSeriesAtPlayhead helpers", () => {
  it("reads the coloured property's value per entity and marks a missing reading as no value", () => {
    const overrides = parsePlayheadValues(
      {
        items: [
          { entity_id: "a", values: [{ property_name: "wind_speed", value: "31.5" }] },
          { entity_id: "b", values: [{ property_name: "temperature_c", value: 12 }] },
        ],
      },
      "wind_speed",
      ["a", "b", "c"],
    );
    expect(overrides.get("a")).toBe(31.5);
    // Carried the property but had no reading at that instant: no value then.
    expect(overrides.get("b")).toBeNull();
    expect(overrides.get("c")).toBeNull();
  });

  it("treats a playhead within two minutes of now as the present", () => {
    const now = 1_800_000_000;
    const base = { startEpochSeconds: now - 86_400, endEpochSeconds: now, rate: 1 as const };
    expect(playheadIsPast({ ...base, playheadEpochSeconds: now - 30 }, now)).toBe(false);
    expect(playheadIsPast({ ...base, playheadEpochSeconds: now - 3_600 }, now)).toBe(true);
  });
});
