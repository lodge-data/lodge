import { describe, expect, it } from "vitest";

import { splitDocumentWorkspaceParagraphs } from "../src/modules/document-workspaces/documentWorkspaceLocations";

describe("splitDocumentWorkspaceParagraphs", () => {
  it("splits materialized document workspace text into citable paragraphs", () => {
    expect(
      splitDocumentWorkspaceParagraphs(
        " First paragraph.\n\nSecond paragraph.\n\n\nThird.",
      ),
    ).toEqual([
      { index: 0, content: "First paragraph." },
      { index: 1, content: "Second paragraph." },
      { index: 2, content: "Third." },
    ]);
  });

  it("returns no paragraphs for blank text", () => {
    expect(splitDocumentWorkspaceParagraphs(" \n\n ")).toEqual([]);
  });
});
