import { describe, expect, it } from "vitest";

import { cleanProperties, isUndecided, PROPERTY_TYPES } from "./propertyDefinitions";
import { propertyKind } from "./propertyKinds";

describe("json properties", () => {
  it("is a declarable type", () => {
    expect(PROPERTY_TYPES).toContain("json");
  });

  it("is never asked whether it changes over time", () => {
    expect(isUndecided({ name: "route", type: "json" })).toBe(false);
    expect(isUndecided({ name: "note", type: "string" })).toBe(true);
  });

  it("never sends a temporal flag and shows as structured", () => {
    const [cleaned] = cleanProperties([{ name: "route", type: "json", temporal: true }]);
    expect(cleaned).toEqual({ name: "route", type: "json", required: false });
    expect(propertyKind({ name: "route", type: "json", temporal: true })).toBe("json");
  });
});
