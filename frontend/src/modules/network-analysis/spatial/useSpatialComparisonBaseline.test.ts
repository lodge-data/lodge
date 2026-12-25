import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";
import { fetchSpatialSnapshotBaseline } from "./useSpatialComparisonBaseline";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));

const placement = {
  id: "transform-1",
  entity_id: "entity-1",
  canonical_name: "Cup",
  entity_type: "object",
  position: [1, 2, 3] as [number, number, number],
  orientation_degrees: [0, 0, 0] as [number, number, number],
  geometry: {
    kind: "box" as const,
    dimensions_m: [0.1, 0.1, 0.2] as [number, number, number],
  },
  frame_path_entity_ids: ["entity-1"],
  observed_at: null,
  confidence: 1,
  color: null,
  icon: null,
};

describe("fetchSpatialSnapshotBaseline", () => {
  beforeEach(() => vi.mocked(apiFetch).mockReset());

  it("loads the complete verified operation input as a comparison baseline", async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      snapshot: {
        id: "snapshot/id",
        site_model_id: "model-1",
        source_operation_run_id: "run-1",
        label: "Input for retrieval",
        captured_at: "2026-08-23T08:00:00Z",
        content_hash: "a".repeat(64),
      },
      placements: [placement],
    });

    const baseline = await fetchSpatialSnapshotBaseline("snapshot/id");

    expect(apiFetch).toHaveBeenCalledWith(
      "/network/spatial-world-snapshots/snapshot%2Fid/placements",
      { signal: undefined },
    );
    expect(baseline).toEqual({
      epochSeconds: Date.parse("2026-08-23T08:00:00Z") / 1000,
      placements: [placement],
      label: "Input for retrieval",
      contentHash: "a".repeat(64),
      siteModelId: "model-1",
    });
  });

  it("rejects an invalid capture time instead of inventing a timeline point", async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      snapshot: {
        id: "snapshot-1",
        site_model_id: "model-1",
        source_operation_run_id: null,
        label: null,
        captured_at: "not-a-time",
        content_hash: "a".repeat(64),
      },
      placements: [],
    });

    await expect(fetchSpatialSnapshotBaseline("snapshot-1")).rejects.toThrow(
      "invalid capture time",
    );
  });
});
