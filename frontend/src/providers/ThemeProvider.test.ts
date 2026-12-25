import { describe, expect, it } from "vitest";

import { normalizeStoredTone, TONES } from "./ThemeProvider";

describe("built-in appearance palettes", () => {
  it("offers only neutral and warm", () => {
    expect(TONES).toEqual(["neutral", "warm"]);
  });

  it("normalizes removed or missing saved palettes to neutral", () => {
    expect(normalizeStoredTone("neutral")).toBe("neutral");
    expect(normalizeStoredTone("warm")).toBe("warm");
    expect(normalizeStoredTone("lodge")).toBe("neutral");
    expect(normalizeStoredTone("neon")).toBe("neutral");
    expect(normalizeStoredTone(null)).toBe("neutral");
  });
});
