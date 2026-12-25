import { describe, expect, it } from "vitest";
import {
  relationshipLocatorLabel,
  relationshipStatusLabel,
  relationshipTypeLabel,
} from "../src/modules/network-analysis/relationshipReadModel";

describe("relationship read-model helpers", () => {
  it("formats shared ontology relationship vocabulary", () => {
    const rel = {
      id: "rel-1",
      source: "entity-a",
      target: "entity-b",
      relationship_type: "works_at",
      review_status: "manual_asserted",
      confidence: 0.91,
      source_kind: "datatable",
      evidence_count: 2,
      freshness: {
        status: "fresh",
        source_kind: "datatable",
        last_updated_at: "2026-05-19T00:00:00Z",
        active_evidence_count: 2,
        stale_evidence_count: 0,
      },
      locators: {
        source: { row_key: "row-1" },
        output: { relationship_id: "rel-1" },
        evidence: [{ column: "employer" }, { column: "role" }],
      },
    };

    expect(relationshipStatusLabel(rel)).toBe(
      "manual asserted · 91% · fresh · 2 evidence · datatable",
    );
    expect(relationshipLocatorLabel(rel)).toBe(
      "source locator · graph locator · 2 evidence locator",
    );
    expect(relationshipTypeLabel(null)).toBe("relationship");
  });
});
