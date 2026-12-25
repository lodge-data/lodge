import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch }));

import {
  coarsestSuggestedGranularity,
  fetchGeoTracks,
  fetchGeoTracksWithGranularityFallback,
  type GeoTracksResult,
} from "./geoTracksApi";

const RESULT: GeoTracksResult = {
  entity_ids: [],
  tracks: [],
  start: "2026-08-01T00:00:00.000Z",
  end: "2026-08-02T00:00:00.000Z",
  granularity: "raw",
  entity_cap: 200,
  point_budget: 10_000,
  provenances: ["observed", "supplied"],
};

describe("geographic track API", () => {
  beforeEach(() => apiFetch.mockReset());

  it("sends the controller window and named entities without a viewport", async () => {
    apiFetch.mockResolvedValue(RESULT);
    await fetchGeoTracks({
      projectId: "11111111-1111-4111-8111-111111111111",
      entityIds: ["22222222-2222-4222-8222-222222222222"],
      start: RESULT.start,
      end: RESULT.end,
      granularity: "hour",
    });

    expect(apiFetch).toHaveBeenCalledWith("/network/geo/tracks", {
      method: "POST",
      body: JSON.stringify({
        project_id: "11111111-1111-4111-8111-111111111111",
        entity_ids: ["22222222-2222-4222-8222-222222222222"],
        start: RESULT.start,
        end: RESULT.end,
        granularity: "hour",
      }),
      signal: undefined,
    });
  });

  it("chooses the coarsest guaranteed retry across over-budget entities", () => {
    expect(
      coarsestSuggestedGranularity({
        ...RESULT,
        tracks: [
          {
            entity_id: "one",
            entity_type: "vehicle",
            status: "over_budget",
            granularity: "raw",
            point_count: 20_000,
            point_budget: 10_000,
            suggested_granularity: "minute",
            segments: [],
          },
          {
            entity_id: "two",
            entity_type: "vehicle",
            status: "over_budget",
            granularity: "raw",
            point_count: 200_000,
            point_budget: 10_000,
            suggested_granularity: "hour",
            segments: [],
          },
        ],
      }),
    ).toBe("hour");
  });

  it("retries the complete request once at that guaranteed granularity", async () => {
    apiFetch
      .mockResolvedValueOnce({
        ...RESULT,
        tracks: [
          {
            entity_id: "one",
            entity_type: "vehicle",
            status: "over_budget",
            granularity: "raw",
            point_count: 20_000,
            point_budget: 10_000,
            suggested_granularity: "minute",
            segments: [],
          },
        ],
      })
      .mockResolvedValueOnce({ ...RESULT, granularity: "minute" });

    await fetchGeoTracksWithGranularityFallback({
      projectId: "11111111-1111-4111-8111-111111111111",
      entityIds: ["22222222-2222-4222-8222-222222222222"],
      start: RESULT.start,
      end: RESULT.end,
    });

    expect(apiFetch).toHaveBeenCalledTimes(2);
    expect(JSON.parse(apiFetch.mock.calls[1][1].body)).toMatchObject({
      granularity: "minute",
      start: RESULT.start,
      end: RESULT.end,
    });
  });
});
