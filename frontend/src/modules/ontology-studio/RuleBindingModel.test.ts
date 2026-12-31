import { describe, expect, it } from "vitest";

import {
  actionInputDefinitions,
  bindingSummary,
  requiredBindingsComplete,
} from "./RuleBindingModel";

describe("pipeline input bindings", () => {
  it("preserves the human action-input metadata", () => {
    expect(
      actionInputDefinitions({
        type: "object",
        required: ["reason"],
        properties: {
          reason: {
            type: "string",
            title: "Reason for escalation",
            description: "Shown to the reviewer.",
          },
        },
      }),
    ).toEqual([
      {
        name: "reason",
        label: "Reason for escalation",
        description: "Shown to the reviewer.",
        type: "string",
        required: true,
      },
    ]);
  });

  it("requires values only for required action inputs", () => {
    const inputs = actionInputDefinitions({
      required: ["reason"],
      properties: { reason: {}, note: {} },
    });
    expect(requiredBindingsComplete(inputs, {})).toBe(false);
    expect(
      requiredBindingsComplete(inputs, {
        reason: { property: "escalation_reason" },
      }),
    ).toBe(true);
  });

  it("describes the saved binding in plain language", () => {
    expect(bindingSummary({ event: "outcome" })).toBe("Event field: outcome");
    expect(bindingSummary({ literal: "Needs attention" })).toBe(
      "Fixed value: Needs attention",
    );
    expect(bindingSummary({ record: "id" })).toBe("This object's ID");
    expect(
      bindingSummary({ linked: { relationship: "assigned_to", property: "email" } }),
    ).toBe("Linked object: email through assigned_to");
  });

  it("counts a linked value as supplied", () => {
    const inputs = actionInputDefinitions({
      required: ["email"],
      properties: { email: {} },
    });
    const linked = { relationship: "assigned_to", property: "email" };
    expect(requiredBindingsComplete(inputs, { email: { linked } })).toBe(true);
  });
});
