import { describe, expect, it } from "vitest";
import { namedLabels } from "./namedLabels";

describe("namedLabels", () => {
  it("keeps saved names and fills the rest from the lookup", () => {
    expect(
      namedLabels(
        { "1": "Saved name" },
        {
          "1": { found: true, name: "Looked up" },
          "2": { found: true, name: "Main Sponsor Board" },
          "3": { found: false },
        },
      ),
    ).toEqual({ "1": "Saved name", "2": "Main Sponsor Board" });
  });
});
