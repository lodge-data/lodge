import { describe, expect, it } from "vitest";

import type { Citation } from "../src/modules/lineage/api";
import { groupCitationsByProperty } from "../src/modules/lineage/useAssetCitations";

function makeCitation(
  edgeId: string,
  targetLocator: Record<string, unknown> | null,
): Citation {
  return {
    edge_id: edgeId,
    direction: "incoming",
    other_kind: "datatable",
    other_id: "00000000-0000-4000-8000-000000000001",
    other_name: "Source",
    accessible: true,
    edge_type: "quotes_from",
    locator: null,
    target_locator: targetLocator,
    emitter_kind: "agent",
    model_id: null,
    conversation_id: null,
    created_by: null,
  };
}

describe("groupCitationsByProperty", () => {
  it("buckets by target_locator.property", () => {
    const result = groupCitationsByProperty([
      makeCitation("e1", { property: "salary" }),
      makeCitation("e2", { property: "department" }),
      makeCitation("e3", { property: "salary" }),
    ]);
    expect(result.get("salary")?.map((c) => c.edge_id)).toEqual(["e1", "e3"]);
    expect(result.get("department")?.map((c) => c.edge_id)).toEqual(["e2"]);
  });

  it("normalizes property keys to lowercase", () => {
    // The grouping has to be robust to writers that emit
    // ``"Salary"`` vs ``"salary"`` — the property bag renders
    // humanized keys, so casing isn't load-bearing for display
    // and the index should match either form.
    const result = groupCitationsByProperty([
      makeCitation("e1", { property: "Salary" }),
      makeCitation("e2", { property: "salary" }),
    ]);
    expect(result.get("salary")?.map((c) => c.edge_id)).toEqual(["e1", "e2"]);
    expect(result.get("Salary")).toBeUndefined();
  });

  it("groups whole-entity citations under the empty-string key", () => {
    // Citations without a property-pinned target_locator go to the
    // catch-all key so callers can render them separately (the
    // bottom AssetCitationsSection on entity info pages).
    const result = groupCitationsByProperty([
      makeCitation("e1", null),
      makeCitation("e2", { other_dimension: "x" }),
      makeCitation("e3", { property: 42 }),
      makeCitation("e4", { property: "year" }),
    ]);
    // ``null``, missing property field, and non-string property all
    // fall through to the empty-string bucket.
    expect(result.get("")?.map((c) => c.edge_id)).toEqual(["e1", "e2", "e3"]);
    expect(result.get("year")?.map((c) => c.edge_id)).toEqual(["e4"]);
  });

  it("returns an empty map for an empty input", () => {
    expect(groupCitationsByProperty([]).size).toBe(0);
  });
});
