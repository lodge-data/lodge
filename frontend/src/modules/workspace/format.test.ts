import { describe, expect, it } from "vitest";

import { formatSize } from "./format";

describe("formatSize", () => {
  it("shows active document extraction instead of a false zero-chunk result", () => {
    expect(formatSize("document", 0, "pending")).toBe("Extracting");
  });

  it("keeps a completed empty document explicit", () => {
    expect(formatSize("document", 0, "complete")).toBe("0 chunks");
  });

  it("preserves the chunk count after extraction", () => {
    expect(formatSize("document", 57, "complete")).toBe("57 chunks");
  });
});
