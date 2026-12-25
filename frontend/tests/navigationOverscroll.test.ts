import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

describe("viewport overscroll policy", () => {
  it("prevents horizontal gestures from becoming browser history navigation", () => {
    const stylesheet = readFileSync(
      new URL("../src/index.css", import.meta.url),
      "utf8",
    );

    expect(stylesheet).toMatch(
      /html\s*\{[^}]*overscroll-behavior-x:\s*none;/s,
    );
  });
});
