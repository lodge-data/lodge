import { describe, expect, it } from "vitest";

import type { Citation } from "../src/modules/lineage/api";
import { groupCitationsByParagraph } from "../src/modules/lineage/useAssetCitations";

function makeCitation(
  edgeId: string,
  targetLocator: Record<string, unknown> | null,
): Citation {
  return {
    edge_id: edgeId,
    direction: "incoming",
    other_kind: "document",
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

describe("groupCitationsByParagraph", () => {
  it("buckets by target_locator.paragraph_id", () => {
    const result = groupCitationsByParagraph([
      makeCitation("e1", { paragraph_id: 0 }),
      makeCitation("e2", { paragraph_id: 2 }),
      makeCitation("e3", { paragraph_id: 0 }),
    ]);
    expect(result.get(0)?.map((c) => c.edge_id)).toEqual(["e1", "e3"]);
    expect(result.get(2)?.map((c) => c.edge_id)).toEqual(["e2"]);
  });

  it("skips citations without a numeric paragraph_id", () => {
    // Document citations pin to chunk_index, which is always a
    // non-negative integer. Non-numeric values are skipped so the
    // footnote-marker render doesn't try to map them onto a
    // chunk — they fall through to the bottom catch-all list.
    const result = groupCitationsByParagraph([
      makeCitation("e1", null),
      makeCitation("e2", { paragraph_id: "1" }), // string, not number
      makeCitation("e3", { paragraph_id: NaN }), // not finite
      makeCitation("e4", { paragraph_id: 7 }),
    ]);
    expect(result.size).toBe(1);
    expect(result.get(7)?.map((c) => c.edge_id)).toEqual(["e4"]);
  });

  it("returns an empty map for an empty input", () => {
    expect(groupCitationsByParagraph([]).size).toBe(0);
  });
});
