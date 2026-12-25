import { describe, expect, it } from "vitest";

import { selectGeoImageryFrame, type GeoImageryFrame } from "./geoImageryLayer";

const frames: GeoImageryFrame[] = [
  {
    id: "before",
    name: "Before",
    url: "/before",
    metadata: {
      captured_at: "2026-08-11T20:45:00-05:00",
      latitude: 39.7555,
      longitude: -105.2211,
    },
  },
  {
    id: "after",
    name: "After",
    url: "/after",
    metadata: {
      captured_at: "2026-08-11T21:07:15-05:00",
      latitude: 39.7555,
      longitude: -105.2211,
    },
  },
];

function temporal(at: string) {
  const playheadEpochSeconds = Date.parse(at) / 1_000;
  return {
    startEpochSeconds: playheadEpochSeconds - 86_400,
    endEpochSeconds: playheadEpochSeconds + 86_400,
    playheadEpochSeconds,
    rate: 60 as const,
  };
}

describe("selectGeoImageryFrame", () => {
  it("selects the newest georeferenced capture at the playhead", () => {
    expect(
      selectGeoImageryFrame(frames, temporal("2026-08-12T02:00:00Z"))?.id,
    ).toBe("before");
    expect(
      selectGeoImageryFrame(frames, temporal("2026-08-12T03:30:00Z"))?.id,
    ).toBe("after");
  });

  it("does not project future or ungeoreferenced evidence", () => {
    expect(
      selectGeoImageryFrame(frames, temporal("2026-08-11T20:00:00Z")),
    ).toBeNull();
    expect(
      selectGeoImageryFrame(
        [
          {
            ...frames[0],
            metadata: { captured_at: frames[0].metadata.captured_at },
          },
        ],
        temporal("2026-08-12T03:00:00Z"),
      ),
    ).toBeNull();
  });

  it("never projects non-image media into the bitmap layer", () => {
    const video = {
      ...frames[0],
      id: "video",
      mediaKind: "video" as const,
    };
    expect(
      selectGeoImageryFrame([video], temporal("2026-08-12T03:00:00Z")),
    ).toBeNull();
  });
});
