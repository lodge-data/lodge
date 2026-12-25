import { describe, expect, it } from "vitest";
import { ApiRequestError } from "@/api/response";
import { defineText } from "@/lib/i18n";
import { cannotLinkConflicts, describeCannotLink } from "./cannotLinkOverride";

const conflict = {
  decision_id: "8d2c",
  entity_names: ["Nora Blake", "N. Blake"] as [string, string],
  decided_at: "2026-10-30T14:02:11",
  decision_note: "Different birth years.",
};

function refused(rawDetail: unknown): ApiRequestError {
  return new ApiRequestError({
    status: 409,
    message: defineText("Merge failed"),
    rawDetail,
  });
}

describe("cannotLinkConflicts", () => {
  it("reads the cannot-links a refused merge names", () => {
    const error = refused({
      code: "protected_cannot_link",
      message: "merge blocked",
      conflicts: [conflict],
    });

    expect(cannotLinkConflicts(error)).toEqual([conflict]);
  });

  it("is null for any other refusal", () => {
    expect(cannotLinkConflicts(refused("already accepted"))).toBeNull();
    expect(
      cannotLinkConflicts(refused({ code: "human_decision_count_mismatch" })),
    ).toBeNull();
    expect(cannotLinkConflicts(new Error("offline"))).toBeNull();
    expect(cannotLinkConflicts(null)).toBeNull();
  });
});

describe("describeCannotLink", () => {
  it("names both records, the day it was decided, and the reason", () => {
    expect(describeCannotLink(conflict)).toBe(
      "Nora Blake / N. Blake (2026-10-30): Different birth years.",
    );
  });

  it("falls back to the decision id for a record with no snapshot name", () => {
    expect(
      describeCannotLink({
        ...conflict,
        entity_names: [null, "N. Blake"],
        decided_at: null,
        decision_note: null,
      }),
    ).toBe("8d2c / N. Blake.");
  });

  it("ends a note without punctuation with a period", () => {
    expect(
      describeCannotLink({ ...conflict, decision_note: "Different birth years " }),
    ).toBe("Nora Blake / N. Blake (2026-10-30): Different birth years.");
  });
});
