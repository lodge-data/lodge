import { describe, expect, it } from "vitest";

import type { AssetDescriptor } from "../src/modules/workspace/api";
import { selectionKey } from "../src/modules/workspace/format";
import {
  applyGroupToggle,
  applySelectAll,
  applyToggle,
} from "../src/modules/workspace/selectionOps";

function asset(
  id: string,
  kind: AssetDescriptor["kind"] = "datatable",
): AssetDescriptor {
  return {
    id,
    kind,
    name: `asset-${id}`,
    project_id: null,
    tenant_id: null,
    created_at: "2026-05-12T00:00:00Z",
    updated_at: "2026-05-12T00:00:00Z",
    archived_at: null,
    last_materialized_at: null,
    staleness: null,
    quality_status: "no_rules",
    size_metric: null,
    owner_id: null,
    source_ref: null,
    tags: [],
    thumbnail: null,
  };
}

describe("applyToggle", () => {
  const a = asset("a");
  const b = asset("b");
  const c = asset("c");
  const d = asset("d");
  const order = [a, b, c, d];

  it("adds an asset when not selected", () => {
    const result = applyToggle(new Set(), a, false, null, order);
    expect(result.selection.has(selectionKey(a))).toBe(true);
    expect(result.anchor).toBe(selectionKey(a));
  });

  it("removes an asset when already selected", () => {
    const initial = new Set([selectionKey(a), selectionKey(b)]);
    const result = applyToggle(initial, a, false, selectionKey(a), order);
    expect(result.selection.has(selectionKey(a))).toBe(false);
    expect(result.selection.has(selectionKey(b))).toBe(true);
    expect(result.anchor).toBe(selectionKey(a));
  });

  it("shift-clicks expand a range forward from the anchor", () => {
    const initial = new Set([selectionKey(a)]);
    const result = applyToggle(initial, c, true, selectionKey(a), order);
    expect(result.selection.has(selectionKey(a))).toBe(true);
    expect(result.selection.has(selectionKey(b))).toBe(true);
    expect(result.selection.has(selectionKey(c))).toBe(true);
    expect(result.selection.has(selectionKey(d))).toBe(false);
    // Anchor stays put so the user can extend further with another
    // shift-click.
    expect(result.anchor).toBe(selectionKey(a));
  });

  it("shift-clicks expand a range backward when anchor is later than target", () => {
    const initial = new Set([selectionKey(d)]);
    const result = applyToggle(initial, b, true, selectionKey(d), order);
    expect(result.selection.has(selectionKey(b))).toBe(true);
    expect(result.selection.has(selectionKey(c))).toBe(true);
    expect(result.selection.has(selectionKey(d))).toBe(true);
    expect(result.selection.has(selectionKey(a))).toBe(false);
  });

  it("preserves existing selection when shift-clicking adds a new range", () => {
    const z = asset("z");
    const orderWithZ = [z, a, b, c, d];
    const initial = new Set([selectionKey(z)]);
    const result = applyToggle(initial, c, true, selectionKey(a), orderWithZ);
    // z stays because it was already selected outside the range.
    expect(result.selection.has(selectionKey(z))).toBe(true);
    expect(result.selection.has(selectionKey(a))).toBe(true);
    expect(result.selection.has(selectionKey(b))).toBe(true);
    expect(result.selection.has(selectionKey(c))).toBe(true);
  });

  it("falls back to plain toggle when shift-click has no anchor", () => {
    const result = applyToggle(new Set(), c, true, null, order);
    expect(result.selection.has(selectionKey(c))).toBe(true);
    expect(result.selection.has(selectionKey(a))).toBe(false);
    expect(result.anchor).toBe(selectionKey(c));
  });

  it("falls back to plain toggle when shift-click anchor is missing from order", () => {
    const result = applyToggle(new Set(), c, true, "datatable:zzz", order);
    expect(result.selection.has(selectionKey(c))).toBe(true);
    expect(result.anchor).toBe(selectionKey(c));
  });

  it("falls back to plain toggle when shift-clicking the anchor itself", () => {
    const initial = new Set([selectionKey(a)]);
    const result = applyToggle(initial, a, true, selectionKey(a), order);
    // Same-asset shift-click toggles the anchor off.
    expect(result.selection.has(selectionKey(a))).toBe(false);
    expect(result.anchor).toBe(selectionKey(a));
  });
});

describe("applyGroupToggle", () => {
  const a = asset("a");
  const b = asset("b");
  const c = asset("c");

  it("adds every asset in the group when none are selected", () => {
    const next = applyGroupToggle(new Set(), [a, b, c]);
    expect(next.has(selectionKey(a))).toBe(true);
    expect(next.has(selectionKey(b))).toBe(true);
    expect(next.has(selectionKey(c))).toBe(true);
  });

  it("adds missing assets when the group is partially selected", () => {
    const initial = new Set([selectionKey(a)]);
    const next = applyGroupToggle(initial, [a, b, c]);
    expect(next.size).toBe(3);
  });

  it("clears the group when every asset is already selected", () => {
    const initial = new Set([
      selectionKey(a),
      selectionKey(b),
      selectionKey(c),
    ]);
    const next = applyGroupToggle(initial, [a, b, c]);
    expect(next.size).toBe(0);
  });

  it("leaves other selected assets untouched when toggling a group", () => {
    const outside = asset("outside");
    const initial = new Set([selectionKey(outside)]);
    const next = applyGroupToggle(initial, [a, b]);
    expect(next.has(selectionKey(outside))).toBe(true);
    expect(next.has(selectionKey(a))).toBe(true);
    expect(next.has(selectionKey(b))).toBe(true);
  });

  it("no-ops on an empty group", () => {
    const initial = new Set([selectionKey(a)]);
    const next = applyGroupToggle(initial, []);
    expect(next).toBe(initial);
  });
});

describe("applySelectAll", () => {
  it("selects every asset in display order", () => {
    const a = asset("a");
    const b = asset("b");
    const result = applySelectAll([a, b]);
    expect(result.selection.size).toBe(2);
    expect(result.selection.has(selectionKey(a))).toBe(true);
    expect(result.selection.has(selectionKey(b))).toBe(true);
    expect(result.anchor).toBe(selectionKey(a));
  });

  it("returns an empty selection with no anchor on an empty list", () => {
    const result = applySelectAll([]);
    expect(result.selection.size).toBe(0);
    expect(result.anchor).toBeNull();
  });
});
