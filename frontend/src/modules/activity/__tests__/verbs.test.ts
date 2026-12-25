import { describe, expect, it } from "vitest";

import type { ActivityEntry } from "@/modules/activity/api";
import { formatVerb } from "@/modules/activity/verbs";

function entry(verb: string, payload: Record<string, unknown>): ActivityEntry {
  return {
    id: "event-1",
    verb,
    payload,
    emitted_at: "2026-11-24T12:00:00Z",
    actor_id: null,
    actor_display_name: "Walt Becker",
    project_id: "project-1",
    asset_kind: "entity",
    asset_id: "entity-1",
  };
}

describe("formatVerb", () => {
  it("names the action an operation ran", () => {
    const ran = entry("ontology.operation.succeeded", {
      operation: "expedite_part",
      operation_display_name: "Expedite part",
    });
    expect(formatVerb(ran)).toBe("ran Expedite part");
  });

  it("falls back to the action's key, then to a plain sentence", () => {
    expect(formatVerb(entry("ontology.operation.failed", { operation: "expedite_part" }))).toBe(
      "ran expedite_part, which failed",
    );
    expect(formatVerb(entry("ontology.operation.cancelled", {}))).toBe("cancelled an operation");
  });

  it("names the action in an approval request by its display name", () => {
    const asked = entry("ontology.operation.approval_requested", {
      operation: "expedite_part",
      operation_display_name: "Expedite part",
    });
    expect(formatVerb(asked)).toBe('requested approval for an operation ("Expedite part")');
  });

  it("says which duplicate a merge folded into the record", () => {
    expect(formatVerb(entry("entity.merged", { retired_name: "KA-PLC214-1AG4" }))).toBe(
      "merged the duplicate record KA-PLC214-1AG4 into this one",
    );
    expect(formatVerb(entry("entity.merged", {}))).toBe("merged a duplicate record into this one");
  });
});
