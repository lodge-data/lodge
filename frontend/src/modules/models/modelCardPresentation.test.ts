import { describe, expect, it } from "vitest";

import { modelCardBody } from "./modelCardPresentation";

describe("modelCardBody", () => {
  it("hides YAML metadata from the rendered document body", () => {
    expect(
      modelCardBody(
        "---\nlibrary_name: transformers\npipeline_tag: text-classification\n---\n\n# Lodge M3\n\n## Uses\n",
      ),
    ).toBe("# Lodge M3\n\n## Uses\n");
  });

  it("preserves markdown without frontmatter", () => {
    expect(modelCardBody("# Existing card\n")).toBe("# Existing card\n");
  });
});
