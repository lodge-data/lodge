import { describe, expect, it } from "vitest";
import { relationshipTotal, sourcedClaimGroups } from "./entityDetailCounts";
import type { EntityDetail, EntityProfileClaimGroup } from "./types";

function claim(
  propertyName: string,
  evidenceCount: number,
): EntityProfileClaimGroup {
  return {
    property_name: propertyName,
    current_value: propertyName,
    evidence_count: evidenceCount,
    source_kinds: [],
    source_counts: {},
    value_fingerprints: [],
    has_conflict: false,
    statuses: [],
    latest_recorded_at: null,
    confidence: null,
  };
}

describe("entity detail counts", () => {
  it("counts only claim groups backed by evidence", () => {
    const entity = {
      profile: {
        claim_groups: [
          claim("canonical_name", 25),
          claim("context_summary", 0),
          claim("record_series", 3),
        ],
      },
    } as EntityDetail;

    expect(
      sourcedClaimGroups(entity).map((group) => group.property_name),
    ).toEqual(["canonical_name", "record_series"]);
  });

  it("uses the server relationship total instead of the rendered preview length", () => {
    const entity = {
      relationships: Array.from({ length: 40 }, () => ({})),
      relationships_window: {
        limit: 250,
        returned: 65,
        has_more: true,
        total: 412,
      },
    } as EntityDetail;

    expect(relationshipTotal(entity)).toBe(412);
  });

  it("falls back to loaded relationships when window metadata is absent", () => {
    const entity = {
      relationships: Array.from({ length: 7 }, () => ({})),
    } as EntityDetail;

    expect(relationshipTotal(entity)).toBe(7);
  });
});
