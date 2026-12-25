import { describe, expect, it } from "vitest";

import { collectTargetProperties } from "./operationContract";

describe("collectTargetProperties", () => {
  it("returns nothing for empty or missing schemas", () => {
    expect(collectTargetProperties(undefined)).toEqual([]);
    expect(collectTargetProperties({})).toEqual([]);
    expect(collectTargetProperties({ version: 1, effects: [] })).toEqual([]);
  });

  it("collects target_property refs from property assignments", () => {
    const schema = {
      version: 1,
      effects: [
        {
          kind: "create_entity",
          entity_type: "email_touch",
          properties: {
            subject: { target_property: "subject" },
            recipient_email: { target_property: "recipient_email" },
            note: { value: "static" },
          },
        },
      ],
    };
    expect(collectTargetProperties(schema)).toEqual([
      "subject",
      "recipient_email",
    ]);
  });

  it("collects refs from canonical names and nested effects, de-duped in order", () => {
    const schema = {
      version: 1,
      effects: [
        {
          kind: "create_entity",
          canonical_name: { target_property: "subject" },
          properties: { body: { target_property: "body" } },
        },
        {
          kind: "update_target_properties",
          // repeats subject; should appear once, keeping first-seen order
          properties: { last_subject: { target_property: "subject" } },
        },
      ],
    };
    expect(collectTargetProperties(schema)).toEqual([
      "subject",
      "body",
    ]);
  });

  it("ignores non-string and empty target_property values", () => {
    const schema = {
      version: 1,
      effects: [
        { properties: { a: { target_property: "" } } },
        { properties: { b: { target_property: 42 } } },
        { properties: { c: { parameter: "touch_name" } } },
      ],
    } as unknown as Parameters<typeof collectTargetProperties>[0];
    expect(collectTargetProperties(schema)).toEqual([]);
  });
});
