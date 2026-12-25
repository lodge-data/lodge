import { describe, expect, it } from "vitest";

import { previewModeForFilename } from "./filePreview";

describe("previewModeForFilename", () => {
  it("routes documents to the page renderer", () => {
    expect(previewModeForFilename("report.docx")).toBe("pages");
    expect(previewModeForFilename("scan.pdf")).toBe("pages");
    expect(previewModeForFilename("deck.PPTX")).toBe("pages");
  });

  it("routes spreadsheets to the read-only workbook viewer", () => {
    expect(previewModeForFilename("model.xlsx")).toBe("workbook");
    expect(previewModeForFilename("legacy.xls")).toBe("workbook");
  });

  it("routes delimited data to the table viewer", () => {
    expect(previewModeForFilename("rows.csv")).toBe("table");
    expect(previewModeForFilename("rows.tsv")).toBe("table");
  });

  it("routes plain text to the text viewer", () => {
    expect(previewModeForFilename("notes.txt")).toBe("text");
    expect(previewModeForFilename("README.md")).toBe("text");
  });

  it("falls back to download for unknown / missing extensions", () => {
    expect(previewModeForFilename("archive.zip")).toBe("download");
    expect(previewModeForFilename(null)).toBe("download");
    expect(previewModeForFilename("noext")).toBe("download");
  });
});
