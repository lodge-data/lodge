import { describe, expect, it } from "vitest";

import type { ProjectAssetPin } from "../src/modules/workspace/api";
import { computePinSwap } from "../src/modules/workspace/usePinnedAssets";

function pin(
  asset_id: string,
  sort_order: number,
  created_at = "2026-05-01T00:00:00Z",
): ProjectAssetPin {
  return {
    id: asset_id,
    project_id: "p",
    asset_kind: "datatable",
    asset_id,
    sort_order,
    created_by: null,
    created_at,
    updated_at: created_at,
  };
}

describe("computePinSwap", () => {
  it("swaps real sort_order values without touching unrelated neighbors", () => {
    // Reviewer's repro: three pins at 0,1,2 ([b, a, c]), click 'up'
    // on `a` (idx=1). The previous synthetic arithmetic produced
    // a=0, b=4 leaving c=2 untouched — final order [a, c, b].
    // The fix swaps real values: a=0, b=1, c untouched at 2.
    const pins = [pin("b", 0), pin("a", 1), pin("c", 2)];

    const plan = computePinSwap(pins, { kind: "datatable", id: "a" }, "up");

    expect(plan).not.toBeNull();
    expect(plan!.first).toEqual({ kind: "datatable", id: "a", sort_order: 0 });
    expect(plan!.second).toEqual({ kind: "datatable", id: "b", sort_order: 1 });
  });

  it("breaks a sort_order tie when neighbors share a value", () => {
    // Two pins both at sort_order=0 (legacy/race). Moving the
    // second one up should still shift visible order; a target
    // value below the neighbor's sort_order is required.
    const pins = [
      pin("a", 0, "2026-05-01T00:00:00Z"),
      pin("b", 0, "2026-05-01T00:00:01Z"),
    ];

    const plan = computePinSwap(pins, { kind: "datatable", id: "b" }, "up");

    expect(plan).not.toBeNull();
    expect(plan!.first.sort_order).toBe(-1); // 'b' targets below 'a'
    expect(plan!.second.sort_order).toBe(0); // 'a' takes 'b's old slot
  });

  it("returns null when moving the first pin up", () => {
    const pins = [pin("a", 0), pin("b", 1)];
    expect(
      computePinSwap(pins, { kind: "datatable", id: "a" }, "up"),
    ).toBeNull();
  });

  it("returns null when moving the last pin down", () => {
    const pins = [pin("a", 0), pin("b", 1)];
    expect(
      computePinSwap(pins, { kind: "datatable", id: "b" }, "down"),
    ).toBeNull();
  });

  it("returns null when the asset is not pinned", () => {
    const pins = [pin("a", 0)];
    expect(
      computePinSwap(pins, { kind: "datatable", id: "z" }, "up"),
    ).toBeNull();
  });

  it("uses created_at as a tiebreaker for the display-order ranking", () => {
    // Two ties on sort_order; the older created_at sorts first.
    // Moving the older one (idx=0) down should only move it past
    // its tie-breaker neighbor, not across the next bucket.
    const pins = [
      pin("a", 0, "2026-05-01T00:00:00Z"),
      pin("b", 0, "2026-05-01T00:00:01Z"),
      pin("c", 5, "2026-05-01T00:00:02Z"),
    ];
    const plan = computePinSwap(pins, { kind: "datatable", id: "a" }, "down");
    expect(plan!.first).toEqual({
      kind: "datatable",
      id: "a",
      sort_order: 1, // a tied with b at 0, target nudged above b
    });
    expect(plan!.second).toEqual({
      kind: "datatable",
      id: "b",
      sort_order: 0,
    });
  });
});
