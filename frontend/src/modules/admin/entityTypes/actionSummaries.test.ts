import { describe, expect, it } from "vitest";

import { effectSummary } from "./actionSummaries";
import { EMPTY_OPERATION_EFFECT_FORM, type OperationParameterForm } from "./types";

const EMPTY_INPUT: OperationParameterForm = {
  id: "input",
  name: "",
  label: "",
  type: "string",
  description: "",
  required: false,
};

describe("effectSummary", () => {
  it("turns unknown effect identifiers into customer-readable action text", () => {
    expect(
      effectSummary(
        {
          ...EMPTY_OPERATION_EFFECT_FORM,
          kind: "upsert_related_entities",
        },
        [],
      ),
    ).toBe("Create or update related records");
  });

  it("names every listed record and the ones a step leaves out", () => {
    const inputs = [
      { ...EMPTY_INPUT, name: "winner", label: "Winning bid (entity id)" },
      { ...EMPTY_INPUT, name: "jobs", label: "Held jobs" },
    ];
    expect(
      effectSummary(
        {
          ...EMPTY_OPERATION_EFFECT_FORM,
          kind: "update_entity_state",
          entityRef: "linked_all:has_bid",
          state: "rejected",
          preserved: {
            kind: "update_entity_state",
            entity_ref: "linked_all:has_bid",
            state: "rejected",
            exclude_refs: ["param:winner"],
          },
        },
        inputs,
      ),
    ).toBe("Move every object linked by has_bid, except the object from Winning bid to rejected");
    expect(
      effectSummary(
        {
          ...EMPTY_OPERATION_EFFECT_FORM,
          kind: "create_relationship",
          fromRef: "target",
          toRef: "param_all:jobs",
          relationshipType: "escalation_holds",
        },
        inputs,
      ),
    ).toBe("Connect this object to every object in Held jobs (escalation_holds)");
  });
});
