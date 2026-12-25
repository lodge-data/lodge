import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  AssetDescriptor,
  AssetTagView,
  WorkspaceFacet,
} from "../src/modules/workspace/api";
import { groupAssets } from "../src/modules/workspace/grouping";

const FROZEN_NOW = new Date("2026-05-15T12:00:00.000Z").getTime();

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date(FROZEN_NOW));
});

afterEach(() => {
  vi.useRealTimers();
});

function makeAsset(overrides: Partial<AssetDescriptor> = {}): AssetDescriptor {
  return {
    id: overrides.id ?? "00000000-0000-0000-0000-000000000001",
    kind: overrides.kind ?? "datatable",
    name: overrides.name ?? "Asset",
    project_id: overrides.project_id ?? null,
    tenant_id: null,
    created_at: overrides.created_at ?? new Date(FROZEN_NOW).toISOString(),
    updated_at: overrides.updated_at ?? new Date(FROZEN_NOW).toISOString(),
    archived_at: overrides.archived_at ?? null,
    last_materialized_at: null,
    staleness: null,
    quality_status: "no_rules",
    size_metric: null,
    owner_id: overrides.owner_id ?? null,
    source_ref: overrides.source_ref ?? null,
    tags: overrides.tags ?? [],
    thumbnail: null,
  };
}

function tag(label: string): AssetTagView {
  return { label, color: null };
}

const FACETS: WorkspaceFacet[] = [
  {
    kind: "transform",
    display_name: "Transform",
    display_plural: "Transforms",
    icon: "transform",
    count: 0,
  },
  {
    kind: "datatable",
    display_name: "Data Table",
    display_plural: "Data Tables",
    icon: "datatable",
    count: 0,
  },
  {
    kind: "document",
    display_name: "Document",
    display_plural: "Documents",
    icon: "document",
    count: 0,
  },
];

describe("groupAssets", () => {
  it("returns null for groupBy=none", () => {
    const groups = groupAssets([makeAsset()], "none", FACETS);
    expect(groups).toBeNull();
  });

  it("returns null for an empty asset list", () => {
    const groups = groupAssets([], "kind", FACETS);
    expect(groups).toBeNull();
  });

  it("groups by kind in facet order with display_plural labels", () => {
    const a1 = makeAsset({ id: "a1", kind: "datatable", name: "DT1" });
    const a2 = makeAsset({
      id: "a2",
      kind: "transform",
      name: "Transform 1",
    });
    const a3 = makeAsset({ id: "a3", kind: "datatable", name: "DT2" });
    const groups = groupAssets([a1, a2, a3], "kind", FACETS);
    expect(groups).not.toBeNull();
    expect(groups!.map((g) => g.label)).toEqual([
      "Transforms",
      "Data Tables",
    ]);
    expect(groups![0].assets.map((a) => a.id)).toEqual(["a2"]);
    expect(groups![1].assets.map((a) => a.id)).toEqual(["a1", "a3"]);
  });

  it("groups by ingest date into Today/This week/This month/Earlier", () => {
    const today = new Date(FROZEN_NOW - 1000 * 60 * 60).toISOString(); // 1h ago
    const week = new Date(FROZEN_NOW - 3 * 24 * 60 * 60 * 1000).toISOString();
    const month = new Date(FROZEN_NOW - 14 * 24 * 60 * 60 * 1000).toISOString();
    const earlier = new Date(
      FROZEN_NOW - 60 * 24 * 60 * 60 * 1000,
    ).toISOString();
    const assets = [
      makeAsset({ id: "earlier", created_at: earlier }),
      makeAsset({ id: "today", created_at: today }),
      makeAsset({ id: "week", created_at: week }),
      makeAsset({ id: "month", created_at: month }),
    ];
    const groups = groupAssets(assets, "ingest_date", FACETS);
    expect(groups!.map((g) => g.label)).toEqual([
      "Today",
      "This week",
      "This month",
      "Earlier",
    ]);
    expect(groups!.map((g) => g.assets.map((a) => a.id))).toEqual([
      ["today"],
      ["week"],
      ["month"],
      ["earlier"],
    ]);
  });

  it("groups by tag and pivots multi-tagged assets into every group", () => {
    const a1 = makeAsset({ id: "a1", tags: [tag("alpha"), tag("beta")] });
    const a2 = makeAsset({ id: "a2", tags: [tag("alpha")] });
    const a3 = makeAsset({ id: "a3", tags: [] });
    const groups = groupAssets([a1, a2, a3], "tag", FACETS);
    expect(groups!.map((g) => g.label)).toEqual(["alpha", "beta", "Untagged"]);
    expect(groups![0].assets.map((a) => a.id)).toEqual(["a1", "a2"]);
    expect(groups![1].assets.map((a) => a.id)).toEqual(["a1"]);
    expect(groups![2].assets.map((a) => a.id)).toEqual(["a3"]);
  });

  it("groups by owner and sinks unowned assets to the bottom", () => {
    const a1 = makeAsset({
      id: "a1",
      owner_id: "11111111-1111-1111-1111-111111111111",
    });
    const a2 = makeAsset({ id: "a2", owner_id: null });
    const a3 = makeAsset({
      id: "a3",
      owner_id: "11111111-1111-1111-1111-111111111111",
    });
    const groups = groupAssets([a1, a2, a3], "owner", FACETS);
    expect(groups!.length).toBe(2);
    expect(groups![0].assets.map((a) => a.id)).toEqual(["a1", "a3"]);
    expect(groups![1].label).toBe("No owner");
    expect(groups![1].assets.map((a) => a.id)).toEqual(["a2"]);
  });

  it("groups by source and sinks sourceless assets to the bottom", () => {
    const sourceA = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa";
    const a1 = makeAsset({ id: "a1", source_ref: sourceA });
    const a2 = makeAsset({ id: "a2", source_ref: null });
    const groups = groupAssets([a1, a2], "source", FACETS);
    expect(groups!.length).toBe(2);
    expect(groups![0].assets.map((a) => a.id)).toEqual(["a1"]);
    expect(groups![1].label).toBe("No source");
  });
});
