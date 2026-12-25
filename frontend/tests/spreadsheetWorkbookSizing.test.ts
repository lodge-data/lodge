import { describe, expect, it } from "vitest";

import {
  normalizeSpreadsheetWorkbookBounds,
  SPREADSHEET_DEFAULT_COLUMN_COUNT,
  SPREADSHEET_DEFAULT_ROW_COUNT,
} from "../src/modules/spreadsheet/workbookSizing";

describe("normalizeSpreadsheetWorkbookBounds", () => {
  it("creates a large default sheet for empty workbook state", () => {
    const normalized = normalizeSpreadsheetWorkbookBounds({}, "workspace-1");
    const sheet = sheet1(normalized);

    expect(normalized.id).toBe("workspace-1");
    expect(sheet.rowCount).toBe(SPREADSHEET_DEFAULT_ROW_COUNT);
    expect(sheet.columnCount).toBe(SPREADSHEET_DEFAULT_COLUMN_COUNT);
    expect(sheet.cellData).toEqual({});
  });

  it("widens undersized sheets without touching cells", () => {
    const normalized = normalizeSpreadsheetWorkbookBounds(
      {
        id: "workbook-1",
        sheetOrder: ["s1"],
        sheets: {
          s1: {
            id: "s1",
            rowCount: 2,
            columnCount: 2,
            cellData: { "1": { "1": { v: "kept" } } },
          },
        },
      },
      "workspace-1",
    );
    const sheet = (normalized.sheets as Record<string, Record<string, unknown>>)
      .s1;

    expect(sheet.rowCount).toBe(SPREADSHEET_DEFAULT_ROW_COUNT);
    expect(sheet.columnCount).toBe(SPREADSHEET_DEFAULT_COLUMN_COUNT);
    expect(sheet.cellData).toEqual({ "1": { "1": { v: "kept" } } });
  });

  it("caps impossible legacy bounds at Excel limits", () => {
    const normalized = normalizeSpreadsheetWorkbookBounds(
      {
        sheets: {
          s1: {
            rowCount: SPREADSHEET_DEFAULT_ROW_COUNT + 20,
            columnCount: SPREADSHEET_DEFAULT_COLUMN_COUNT + 20,
            cellData: {
              "0": { "0": { v: "kept" } },
              [String(SPREADSHEET_DEFAULT_ROW_COUNT)]: {
                "0": { v: "too low" },
              },
              "1": {
                [String(SPREADSHEET_DEFAULT_COLUMN_COUNT)]: { v: "too wide" },
              },
            },
          },
        },
      },
      "workspace-1",
    );
    const sheet = (normalized.sheets as Record<string, Record<string, unknown>>)
      .s1;

    expect(sheet.rowCount).toBe(SPREADSHEET_DEFAULT_ROW_COUNT);
    expect(sheet.columnCount).toBe(SPREADSHEET_DEFAULT_COLUMN_COUNT);
    expect(sheet.cellData).toEqual({ "0": { "0": { v: "kept" } } });
  });
});

function sheet1(state: Record<string, unknown>): Record<string, unknown> {
  return (state.sheets as Record<string, Record<string, unknown>>).sheet1;
}
