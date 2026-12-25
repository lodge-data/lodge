import { describe, expect, it } from "vitest";

import {
  cascadedRelationKeys,
  reviewSelection,
  reviewStatusTone,
  type ReviewRelationItem,
} from "./extractionReviewApi";

function relation(
  key: string,
  subject: string | null,
  object: string | null,
): ReviewRelationItem {
  return {
    key,
    subject: { key: subject, name: subject ?? "unknown" },
    predicate: "employed_by",
    object: { key: object, name: object ?? "unknown" },
    polarity: "asserted",
    qualifiers: [],
    evidence: [],
  };
}

const relations = [
  relation("r0", "e1", "e0"),
  relation("r1", "e1", "e2"),
  relation("r2", null, "e0"),
];

describe("extraction review selection", () => {
  it("drops relations whose subject or object entity is excluded", () => {
    expect(
      [...cascadedRelationKeys(relations, new Set(["e0"]))].sort(),
    ).toEqual(["r0", "r2"]);
    expect(
      [...cascadedRelationKeys(relations, new Set(["e1"]))].sort(),
    ).toEqual(["r0", "r1"]);
  });

  it("does not count an explicitly excluded relation twice", () => {
    expect([...cascadedRelationKeys(relations, new Set(["e0", "r0"]))]).toEqual(
      ["r2"],
    );
  });

  it("counts the items an acceptance would write", () => {
    const detail = { records_count: 3, relations_count: 3, relations };

    expect(reviewSelection(detail, new Set())).toMatchObject({
      included: 6,
      total: 6,
    });
    expect(reviewSelection(detail, new Set(["e0"]))).toMatchObject({
      included: 3,
      total: 6,
    });
    expect(reviewSelection(detail, new Set(["r1"]))).toMatchObject({
      included: 5,
      total: 6,
    });
  });

  it("colours decided reviews by outcome", () => {
    expect(reviewStatusTone("pending")).toBe("warning");
    expect(reviewStatusTone("partially_accepted")).toBe("success");
    expect(reviewStatusTone("rejected")).toBe("danger");
    expect(reviewStatusTone("superseded")).toBe("neutral");
  });
});
