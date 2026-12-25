import { describe, expect, it } from "vitest";

import { sizeSheetToContent } from "./workbookContentSizing";

function firstRow(...values: string[]) {
  const sheet = sizeSheetToContent({
    cellData: { 0: Object.fromEntries(values.map((v, column) => [column, { v }])) },
  });
  const cells = sheet.cellData as Record<string, Record<string, { s?: { tb?: number } }>>;
  const rows = sheet.rowData as Record<string, { h?: number }>;
  return { wrap: Object.values(cells[0]).map((cell) => cell.s?.tb), height: rows[0]?.h };
}

describe("sizeSheetToContent", () => {
  it("wraps text that needs a few lines and makes room for them", () => {
    const { wrap, height } = firstRow("SHP-1042", "word ".repeat(30));

    expect(wrap).toEqual([undefined, 3]);
    expect(height).toBeGreaterThan(40);
    expect(height).toBeLessThan(200);
  });

  it("clips a very long value instead of growing its row past the screen", () => {
    expect(firstRow("SHP-1042", "-111.651382,35.198323|".repeat(5000))).toEqual({
      wrap: [undefined, 2],
      height: undefined,
    });
    expect(firstRow("line\n".repeat(400)).height).toBeUndefined();
  });
});
