import { describe, expect, it } from "vitest";

import { spreadsheetSelectionFromLocator } from "@/modules/spreadsheet/spreadsheetLocatorSelection";

describe("spreadsheetSelectionFromLocator", () => {
  const snapshot = {
    custom: {
      lodge: {
        row_ids: Array.from({ length: 25 }, (_, index) => `row:${index}`),
      },
    },
    sheets: {
      sheet1: { id: "sheet1", name: "Contacts" },
    },
  };

  it("focuses row locators carried on spreadsheet citation links", () => {
    expect(
      spreadsheetSelectionFromLocator(
        snapshot,
        "spreadsheet_workspace",
        {
          identity: { row_number: 18 },
          row_ids: [18],
          columns: Array.from({ length: 56 }, (_, index) => `column_${index}`),
        },
        null,
      ),
    ).toEqual({
      sheetId: "sheet1",
      startRow: 18,
      endRow: 18,
      startColumn: 0,
      endColumn: 55,
    });
  });

  it("falls back to ordinal row locators when the workbook lacks stable row ids", () => {
    expect(
      spreadsheetSelectionFromLocator(
        { sheets: { sheet1: { id: "sheet1", name: "Contacts" } } },
        "spreadsheet_workspace",
        { row_ids: [18] },
        3,
      ),
    ).toEqual({
      sheetId: "sheet1",
      startRow: 17,
      endRow: 17,
      startColumn: 0,
      endColumn: 2,
    });
  });

  it("still focuses A1-style spreadsheet locators", () => {
    expect(
      spreadsheetSelectionFromLocator(
        snapshot,
        "spreadsheet_workspace",
        { sheet: "Contacts", range: "B2:D4" },
        null,
      ),
    ).toEqual({
      sheetId: "sheet1",
      startRow: 1,
      endRow: 3,
      startColumn: 1,
      endColumn: 3,
    });
  });

  it("resolves a datatable row key through the workbook's stable row IDs", () => {
    expect(
      spreadsheetSelectionFromLocator(
        snapshot,
        "datatable",
        { row_key: "row:18" },
        2,
      ),
    ).toEqual({
      sheetId: "sheet1",
      startRow: 19,
      endRow: 19,
      startColumn: 0,
      endColumn: 1,
    });
  });
});
