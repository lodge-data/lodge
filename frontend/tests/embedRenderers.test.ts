import { describe, expect, it } from "vitest";
import { EMBED_SOURCE_TYPES } from "@/pages/embedSourceTypes";
import { PUBLISHABLE_SOURCE_TYPES } from "@/modules/publishing/api";

describe("public embed renderer registry", () => {
  it("covers every publishable source type", () => {
    expect(new Set(EMBED_SOURCE_TYPES)).toEqual(
      new Set(PUBLISHABLE_SOURCE_TYPES),
    );
  });
});
