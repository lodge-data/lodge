import { describe, expect, it } from "vitest";

import {
  documentPreviewForLocator,
  spreadsheetPreviewForLocator,
} from "../src/modules/lineage/provenancePreviews";

describe("provenance preview helpers", () => {
  it("builds document paragraph and span previews", () => {
    const text = "First paragraph.\n\nSecond paragraph.";

    expect(documentPreviewForLocator(text, { paragraph_id: 1 })).toEqual({
      label: "Paragraph 1",
      text: "Second paragraph.",
    });
    expect(
      documentPreviewForLocator(text, { start_offset: 0, end_offset: 5 }),
    ).toEqual({
      label: "Characters 0-5",
      text: "First",
    });
  });

  it("builds spreadsheet previews from cell and range locators", () => {
    const snapshot = {
      sheets: {
        s1: {
          name: "Claims",
          cellData: {
            "0": { "0": { v: "name" }, "1": { v: "risk" } },
            "1": { "0": { v: "Acme" }, "1": { v: 7 } },
          },
        },
      },
    };

    expect(
      spreadsheetPreviewForLocator(snapshot, {
        sheet: "Claims",
        range: "A2:B2",
      }),
    ).toEqual({
      label: "A2:B2",
      columns: ["Cell", "Value"],
      rows: [
        { address: "Claims!A2", values: ["Claims!A2", "Acme"] },
        { address: "Claims!B2", values: ["Claims!B2", "7"] },
      ],
    });
  });
});
