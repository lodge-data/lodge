import { describe, expect, it } from "vitest";
import { selectionFromSourceIdentity } from "@/modules/spreadsheet/useSpreadsheetSourceNavigation";
import { headerSnapshot } from "@/modules/spreadsheet/serverBackedWorkbook";

describe("spreadsheet source identities", () => {
  const source = {
    first_row_index: 1199,
    matching_rows: 2,
    identity: { provider_id: 1199, gender: "female" },
  };
  const sheet = {
    rowCount: 10,
    cellData: {
      0: { 0: { v: "gender" }, 1: { v: "provider_id" } },
      1: { 0: { v: "male" }, 1: { v: "1199" } },
      3: { 0: { v: "female" }, 1: { v: "1199" } },
      6: { 0: { v: "female" }, 1: { v: "1199" } },
    },
  };

  it("finds the full identity after workbook rows and columns have moved", () => {
    expect(
      selectionFromSourceIdentity({ sheets: { sheet1: sheet } }, source, false),
    ).toEqual({
      sheetId: "sheet1",
      startRow: 3,
      endRow: 3,
      startColumn: 0,
      endColumn: 1,
    });
  });

  it("does not use the original offset when an edited workbook lacks the identity", () => {
    expect(
      selectionFromSourceIdentity(
        { sheets: { sheet1: sheet } },
        { ...source, first_row_index: 0, identity: { provider_id: 42 } },
        false,
      ),
    ).toBeNull();
  });

  it("adds exactly one header row for a server-backed table", () => {
    const snapshot = headerSnapshot({
      name: "Source",
      columns: ["provider_id", "gender"],
      totalRows: 1201,
      firstPage: null,
    });
    expect(selectionFromSourceIdentity(snapshot, source, true)).toEqual({
      sheetId: "sheet1",
      startRow: 1200,
      endRow: 1200,
      startColumn: 0,
      endColumn: 1,
    });
    expect(
      selectionFromSourceIdentity(
        snapshot,
        { ...source, first_row_index: 1201 },
        true,
      ),
    ).toBeNull();
    expect(
      selectionFromSourceIdentity(
        snapshot,
        { ...source, first_row_index: null, matching_rows: 0 },
        true,
      ),
    ).toBeNull();
  });
});
