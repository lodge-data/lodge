import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";
import { fetchSpatialCoverageProjection } from "./useSpatialCoverageProjection";

vi.mock("@/api/client", () => ({
  apiFetch: vi.fn(),
  ApiRequestError: class ApiRequestError extends Error {},
}));

function response() {
  return {
    algorithm: "lodge.coverage-occupancy.v1",
    site_model_id: "model/1",
    frame_entity_id: "room-1",
    resolution_m: 0.1,
    source_evidence_hash: "a".repeat(64),
    projection_hash: "b".repeat(64),
    ray_count: 0,
    cell_update_count: 0,
    cell_count: 0,
    frontier_count: 0,
    cells: [],
    frontiers: [],
    observer_tracks: [],
  };
}

describe("fetchSpatialCoverageProjection", () => {
  beforeEach(() => vi.mocked(apiFetch).mockReset());

  it("requests the governed model projection with its complete filter window", async () => {
    vi.mocked(apiFetch).mockResolvedValue(response());
    const expectedParams = new URLSearchParams({
      frame_entity_id: "room-1",
      observed_before_epoch_seconds: "1787659200",
      resolution_m: "0.1",
    });

    await expect(
      fetchSpatialCoverageProjection("model/1", "room-1", 1787659200),
    ).resolves.toMatchObject({ projection_hash: "b".repeat(64) });
    expect(apiFetch).toHaveBeenCalledWith(
      `/network/site-models/model%2F1/coverage-projection?${expectedParams}`,
      { signal: undefined },
    );
  });

  it("rejects a response bound to another model or coordinate frame", async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      ...response(),
      frame_entity_id: "other-room",
    });

    await expect(
      fetchSpatialCoverageProjection("model/1", "room-1", 1787659200),
    ).rejects.toThrow("The exploration map response is invalid.");
  });
});
