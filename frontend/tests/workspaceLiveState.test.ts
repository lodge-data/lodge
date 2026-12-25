import { describe, expect, it } from "vitest";

import type {
  AssetDescriptor,
  AssetLiveAttachment,
  WorkspaceResponse,
} from "@/modules/workspace/api";
import {
  readFiltersFromSearch,
  writeFiltersToSearch,
  type LoadState,
} from "@/modules/workspace/projectWorkspaceState";
import { updateLiveProducerState } from "@/modules/workspace/liveState";

function live(overrides: Partial<AssetLiveAttachment> = {}): AssetLiveAttachment {
  return {
    state: "running",
    run_id: "run-1",
    definition_id: "definition-1",
    trigger_id: "trigger-1",
    trigger_key: "market-stream",
    pipeline_name: "Market stream",
    run_status: "running",
    attached_via: "direct_output",
    updated_at: "2026-06-20T14:00:00Z",
    ...overrides,
  };
}

function asset(
  id: string,
  liveAttachment: AssetLiveAttachment | null,
): AssetDescriptor {
  return {
    id,
    kind: "datatable",
    name: id,
    project_id: "project-1",
    tenant_id: "tenant-1",
    created_at: "2026-06-20T14:00:00Z",
    updated_at: "2026-06-20T14:00:00Z",
    archived_at: null,
    last_materialized_at: null,
    staleness: "unknown",
    quality_status: "not_run",
    size_metric: null,
    owner_id: null,
    source_ref: null,
    tags: [],
    thumbnail: null,
    live: liveAttachment,
  };
}

function readyState(assets: AssetDescriptor[]): LoadState {
  const response: WorkspaceResponse = {
    project_id: "project-1",
    total: assets.length,
    total_exact: true,
    limit: 50,
    offset: 0,
    assets,
    facets: [],
    tag_facets: [],
    search_degraded: false,
    search_warning: null,
  };
  return { status: "ready", data: response, assets };
}

describe("workspace live filters", () => {
  it("round-trips the live-only filter through URL search params", () => {
    const filters = readFiltersFromSearch(new URLSearchParams("live=true"));

    expect(filters.liveOnly).toBe(true);
    const next = writeFiltersToSearch(
      { ...filters, liveOnly: true },
      new URLSearchParams("q=prices"),
    );
    expect(next.get("live")).toBe("true");
    expect(next.get("q")).toBe("prices");

    const cleared = writeFiltersToSearch(
      { ...filters, liveOnly: false },
      next,
    );
    expect(cleared.has("live")).toBe(false);
  });
});

describe("updateLiveProducerState", () => {
  it("optimistically updates every visible asset attached to the same live trigger", () => {
    const first = asset("direct-table", live());
    const sibling = asset(
      "analysis-workspace",
      live({ run_id: "older-run", attached_via: "bound_datatable" }),
    );
    const other = asset(
      "other-stream",
      live({ run_id: "run-2", trigger_id: "trigger-2" }),
    );
    const current = readyState([first, sibling, other]);

    const next = updateLiveProducerState(current, first, "pausing");

    expect(next.status).toBe("ready");
    if (next.status !== "ready") return;
    expect(next.assets.map((row) => row.live?.state)).toEqual([
      "pausing",
      "pausing",
      "running",
    ]);
    expect(next.data.assets.map((row) => row.live?.state)).toEqual([
      "pausing",
      "pausing",
      "running",
    ]);
  });

  it("falls back to run id when a live attachment has no trigger id", () => {
    const selected = asset("legacy-output", live({ trigger_id: null }));
    const sibling = asset(
      "legacy-workspace",
      live({ trigger_id: null, attached_via: "bound_datatable" }),
    );

    const next = updateLiveProducerState(
      readyState([selected, sibling]),
      selected,
      "paused",
    );

    expect(next.status).toBe("ready");
    if (next.status !== "ready") return;
    expect(next.assets.map((row) => row.live?.state)).toEqual([
      "paused",
      "paused",
    ]);
  });
});
