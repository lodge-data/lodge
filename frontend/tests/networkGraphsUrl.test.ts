import { describe, expect, it } from "vitest";

import { parseGraphsFromParams } from "../src/modules/network-analysis/graphsUrl";

describe("parseGraphsFromParams", () => {
  it("parses legacy network mapping asset links without a display name", () => {
    const id = "55555555-6666-7777-8888-999999999999";
    const params = new URLSearchParams({ source: "mapping", id });

    expect(parseGraphsFromParams(params)).toEqual([
      { kind: "mapping", id, name: "" },
    ]);
  });
});
