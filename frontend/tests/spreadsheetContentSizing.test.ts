import { describe, expect, it } from "vitest";
import { normalizeSpreadsheetWorkbookBounds } from "@/modules/spreadsheet/workbookSizing";
import { sizeSheetToContent } from "@/modules/spreadsheet/workbookContentSizing";

describe("spreadsheet content sizing", () => {
  it("fits each unsized column to complete values through the workbook load path", () => {
    const cellData = {
      0: { 0: { v: "Name" }, 1: { v: "Organization" } },
      1: {
        0: { v: "Jordan Avery Carter" },
        1: { v: "Northstar State University, Northstar Athletics" },
      },
    };
    const workbook = normalizeSpreadsheetWorkbookBounds(
      { sheets: { s1: { cellData, defaultColumnWidth: 88 } } },
      "test",
    );
    const sheet = (workbook.sheets as Record<string, Record<string, unknown>>)
      .s1;
    const columns = sheet.columnData as Record<string, { w: number }>;
    expect(columns[0].w).toBeGreaterThan(100);
    expect(columns[1].w).toBeGreaterThan(columns[0].w);
    expect(sheet.cellData).toEqual(cellData);
    expect(cellData[1][1].v).toBe(
      "Northstar State University, Northstar Athletics",
    );
  });

  it("preserves saved dimensions, formatting, and the original snapshot", () => {
    const sheet = {
      columnData: { 0: { w: 120, hd: 1 } },
      rowData: { 0: { h: 38 } },
      cellData: {
        0: { 0: { v: "A very long deliberately clipped value", s: { tb: 2 } } },
      },
    };
    const before = structuredClone(sheet);
    expect(sizeSheetToContent(sheet)).toEqual(sheet);
    expect(sheet).toEqual(before);
    expect(sizeSheetToContent({ ...sheet, defaultColumnWidth: 140 })).toEqual({
      ...sheet,
      defaultColumnWidth: 140,
    });
  });

  it("wraps long values and multiline headers with enough row height without losing styles or text", () => {
    const value = "A full detailed organization name ".repeat(20);
    const sheet = sizeSheetToContent(
      {
        cellData: {
          0: { 0: { v: "First line\nSecond line", s: "heading" } },
          1: { 0: { v: value } },
        },
      },
      { heading: { bl: 1, cl: { rgb: "#112233" } } },
    );
    expect(
      (sheet.columnData as Record<string, { w: number }>)[0].w,
    ).toBeLessThanOrEqual(480);
    expect(
      (sheet.rowData as Record<string, { h: number }>)[1].h,
    ).toBeGreaterThan(40);
    const cells = sheet.cellData as Record<
      string,
      Record<string, { v: string; s: unknown }>
    >;
    expect(cells[1][0].v).toBe(value);
    expect(cells[0][0].s).toEqual({ bl: 1, cl: { rgb: "#112233" }, tb: 3 });
  });
  it("accounts for word boundaries when wrapped rows need more lines than text width alone predicts", () => {
    const value = Array(3).fill("W".repeat(30)).join(" ");
    const sheet = sizeSheetToContent({ cellData: { 0: { 0: { v: value } } } });
    const rows = sheet.rowData as Record<string, { h: number }>;
    expect(rows[0].h).toBeGreaterThanOrEqual(66);
  });
});
