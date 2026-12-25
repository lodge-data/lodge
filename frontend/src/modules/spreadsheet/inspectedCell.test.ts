import { describe, expect, it } from "vitest";
import { columnLetters } from "./a1Notation";
import { readCell } from "./inspectedCell";

describe("columnLetters", () => {
  it("names columns the way spreadsheets do", () => {
    expect([0, 25, 26, 27, 51, 52, 701, 702].map(columnLetters)).toEqual([
      "A",
      "Z",
      "AA",
      "AB",
      "AZ",
      "BA",
      "ZZ",
      "AAA",
    ]);
  });
});

describe("readCell", () => {
  const grid: Record<string, unknown> = {
    "0:16": "memberships",
    "86:16": '[{"project": {"name": "Board"}}]',
    "86:3": null,
  };
  const sheet = {
    getRange: (row: number, column: number) => ({
      getValue: () => grid[`${row}:${column}`],
    }),
  };

  it("reads the full value and names the column from the header row", () => {
    expect(readCell(sheet, 86, 16, true)).toEqual({
      row: 86,
      columnIndex: 16,
      address: "Q87",
      column: "memberships",
      value: '[{"project": {"name": "Board"}}]',
    });
  });

  it("leaves the column unnamed without a header row or on the header itself", () => {
    expect(readCell(sheet, 86, 16, false).column).toBeNull();
    expect(readCell(sheet, 0, 16, true)).toEqual({
      row: 0,
      columnIndex: 16,
      address: "Q1",
      column: null,
      value: "memberships",
    });
  });

  it("reads an empty cell as empty text", () => {
    expect(readCell(sheet, 86, 3, true).value).toBe("");
  });
});
