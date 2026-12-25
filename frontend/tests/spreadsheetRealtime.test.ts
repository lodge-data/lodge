import { describe, expect, it } from "vitest";
import * as Y from "yjs";
import {
  SPREADSHEET_DEFAULT_COLUMN_COUNT,
  SPREADSHEET_DEFAULT_ROW_COUNT,
} from "../src/modules/spreadsheet/workbookSizing";
import {
  addSpreadsheetCellComment,
  applyYDocWorkbookToUniver,
  recordSpreadsheetCellEditHistory,
  spreadsheetCommentsForSelection,
  spreadsheetEditHistoryForSelection,
  syncWorkbookRangesToYDoc,
  syncWorkbookSnapshotToYDoc,
  workbookStateFromYDoc,
} from "../src/modules/spreadsheet/yjsWorkbook";

describe("spreadsheet realtime workbook Yjs codec", () => {
  it("merges independent cell edits from two docs", () => {
    const initial = workbook({
      "0": { "0": { v: "name" }, "1": { v: "score" } },
    });
    const left = new Y.Doc();
    const right = new Y.Doc();
    syncWorkbookSnapshotToYDoc(left, initial, { replaceCells: true });
    Y.applyUpdate(right, Y.encodeStateAsUpdate(left));

    const leftSnapshot = workbook({
      "0": { "0": { v: "Ada" }, "1": { v: "score" } },
    });
    syncWorkbookRangesToYDoc(left, leftSnapshot, [
      {
        sheetId: "sheet1",
        startRow: 0,
        endRow: 0,
        startColumn: 0,
        endColumn: 0,
      },
    ]);
    const rightSnapshot = workbook({
      "0": { "0": { v: "name" }, "1": { v: 99 } },
    });
    syncWorkbookRangesToYDoc(right, rightSnapshot, [
      {
        sheetId: "sheet1",
        startRow: 0,
        endRow: 0,
        startColumn: 1,
        endColumn: 1,
      },
    ]);

    Y.applyUpdate(left, Y.encodeStateAsUpdate(right));
    Y.applyUpdate(right, Y.encodeStateAsUpdate(left));

    const materialized = workbookStateFromYDoc(left, {});
    const cells = (
      materialized.sheets as {
        sheet1: { cellData: Record<string, Record<string, { v: unknown }>> };
      }
    ).sheet1.cellData;
    expect(cells["0"]["0"].v).toBe("Ada");
    expect(cells["0"]["1"].v).toBe(99);
  });

  it("deletes cells when a synced range is blank in the local snapshot", () => {
    const doc = new Y.Doc();
    syncWorkbookSnapshotToYDoc(
      doc,
      workbook({ "0": { "0": { v: "temporary" } } }),
      { replaceCells: true },
    );

    syncWorkbookRangesToYDoc(doc, workbook({ "0": {} }), [
      {
        sheetId: "sheet1",
        startRow: 0,
        endRow: 0,
        startColumn: 0,
        endColumn: 0,
      },
    ]);

    const materialized = workbookStateFromYDoc(doc, {});
    const cells = (
      materialized.sheets as {
        sheet1: { cellData: Record<string, Record<string, { v: unknown }>> };
      }
    ).sheet1.cellData;
    expect(cells["0"]).toBeUndefined();
  });

  it("keeps stale realtime sheet metadata from shrinking the workbook grid", () => {
    const doc = new Y.Doc();
    syncWorkbookSnapshotToYDoc(
      doc,
      {
        id: "workbook-1",
        sheetOrder: ["sheet1"],
        sheets: {
          sheet1: {
            id: "sheet1",
            name: "Sheet1",
            rowCount: 20,
            columnCount: 7,
            cellData: {
              "0": {
                "6": { v: "last old column" },
              },
            },
          },
        },
      },
      { replaceCells: true },
    );

    const materialized = workbookStateFromYDoc(doc, {});
    const sheet = (
      materialized.sheets as {
        sheet1: {
          rowCount: unknown;
          columnCount: unknown;
          cellData: Record<string, Record<string, { v: unknown }>>;
        };
      }
    ).sheet1;
    expect(sheet.rowCount).toBe(SPREADSHEET_DEFAULT_ROW_COUNT);
    expect(sheet.columnCount).toBe(SPREADSHEET_DEFAULT_COLUMN_COUNT);
    expect(sheet.cellData["0"]["6"].v).toBe("last old column");
  });

  it("applies stale realtime sheet metadata to Univer with normalized bounds", () => {
    const doc = new Y.Doc();
    syncWorkbookSnapshotToYDoc(
      doc,
      workbook({
        "0": {
          "6": { v: "last old column" },
        },
      }),
      { replaceCells: true },
    );

    let rowCount = 5;
    let columnCount = 7;
    const sheet = {
      getSheetId: () => "sheet1",
      getSheetName: () => "Sheet1",
      setName: () => sheet,
      getMaxRows: () => rowCount,
      getMaxColumns: () => columnCount,
      setRowCount: (rows: number) => {
        rowCount = rows;
        return sheet;
      },
      setColumnCount: (columns: number) => {
        columnCount = columns;
        return sheet;
      },
    };
    const workbookFacade = {
      getId: () => "workbook-1",
      save: () => workbook({}),
      getSheets: () => [sheet],
      getActiveSheet: () => sheet,
      getSheetBySheetId: (sheetId: string) =>
        sheetId === "sheet1" ? sheet : null,
      create: () => sheet,
      deleteSheet: () => true,
    };

    applyYDocWorkbookToUniver({
      document: doc,
      workbook: workbookFacade,
      univerAPI: {
        syncExecuteCommand: () => undefined,
      },
    });

    expect(rowCount).toBe(SPREADSHEET_DEFAULT_ROW_COUNT);
    expect(columnCount).toBe(SPREADSHEET_DEFAULT_COLUMN_COUNT);
  });

  it("records edit attribution history per changed cell", () => {
    const doc = new Y.Doc();
    const editedAt = new Date("2026-05-06T12:00:00.000Z");

    recordSpreadsheetCellEditHistory(
      doc,
      [
        {
          sheetId: "sheet1",
          startRow: 1,
          endRow: 1,
          startColumn: 2,
          endColumn: 3,
        },
      ],
      { userId: "u1", name: "Ada" },
      { editedAt },
    );

    expect(
      spreadsheetEditHistoryForSelection(doc, {
        sheetId: "sheet1",
        startRow: 1,
        endRow: 1,
        startColumn: 2,
        endColumn: 2,
      }),
    ).toMatchObject([
      {
        sheetId: "sheet1",
        row: 1,
        column: 2,
        userId: "u1",
        userName: "Ada",
        editedAt: "2026-05-06T12:00:00.000Z",
      },
    ]);
    expect(
      spreadsheetEditHistoryForSelection(doc, {
        sheetId: "sheet1",
        startRow: 1,
        endRow: 1,
        startColumn: 3,
        endColumn: 3,
      }),
    ).toHaveLength(1);
  });

  it("keeps the latest twenty attribution records for a cell", () => {
    const doc = new Y.Doc();
    for (let index = 0; index < 22; index++) {
      recordSpreadsheetCellEditHistory(
        doc,
        [
          {
            sheetId: "sheet1",
            startRow: 0,
            endRow: 0,
            startColumn: 0,
            endColumn: 0,
          },
        ],
        { userId: `u${index}`, name: `User ${index}` },
        { editedAt: new Date(Date.UTC(2026, 4, 6, 12, index)) },
      );
    }

    const history = spreadsheetEditHistoryForSelection(doc, {
      sheetId: "sheet1",
      startRow: 0,
      endRow: 0,
      startColumn: 0,
      endColumn: 0,
    });

    expect(history).toHaveLength(20);
    expect(history[0].userName).toBe("User 21");
    expect(history[19].userName).toBe("User 2");
  });

  it("stores per-cell comments with normalized mentions", () => {
    const doc = new Y.Doc();
    const selection = {
      sheetId: "sheet1",
      startRow: 2,
      endRow: 2,
      startColumn: 3,
      endColumn: 3,
    };

    const comment = addSpreadsheetCellComment(
      doc,
      selection,
      { userId: "u1", name: "Ada" },
      "Please check this with @Grace and @grace",
      { createdAt: new Date("2026-05-06T12:00:00.000Z") },
    );

    expect(comment?.mentions).toEqual(["grace"]);
    expect(spreadsheetCommentsForSelection(doc, selection)).toMatchObject([
      {
        sheetId: "sheet1",
        row: 2,
        column: 3,
        userId: "u1",
        userName: "Ada",
        body: "Please check this with @Grace and @grace",
        mentions: ["grace"],
        createdAt: "2026-05-06T12:00:00.000Z",
      },
    ]);
    expect(
      spreadsheetCommentsForSelection(doc, {
        ...selection,
        startColumn: 4,
        endColumn: 4,
      }),
    ).toHaveLength(0);
  });

  it("merges concurrent comments on the same cell", () => {
    const left = new Y.Doc();
    const right = new Y.Doc();
    Y.applyUpdate(right, Y.encodeStateAsUpdate(left));
    const selection = {
      sheetId: "sheet1",
      startRow: 2,
      endRow: 2,
      startColumn: 3,
      endColumn: 3,
    };

    addSpreadsheetCellComment(
      left,
      selection,
      { userId: "u1", name: "Ada" },
      "Left comment",
      { createdAt: new Date("2026-05-06T12:00:00.000Z") },
    );
    addSpreadsheetCellComment(
      right,
      selection,
      { userId: "u2", name: "Grace" },
      "Right comment",
      { createdAt: new Date("2026-05-06T12:01:00.000Z") },
    );

    Y.applyUpdate(left, Y.encodeStateAsUpdate(right));
    Y.applyUpdate(right, Y.encodeStateAsUpdate(left));

    expect(spreadsheetCommentsForSelection(left, selection)).toMatchObject([
      { userName: "Ada", body: "Left comment" },
      { userName: "Grace", body: "Right comment" },
    ]);
    expect(spreadsheetCommentsForSelection(right, selection)).toHaveLength(2);
  });

  it("keeps the latest one hundred comments for a cell", () => {
    const doc = new Y.Doc();
    const selection = {
      sheetId: "sheet1",
      startRow: 0,
      endRow: 0,
      startColumn: 0,
      endColumn: 0,
    };

    for (let index = 0; index < 102; index++) {
      addSpreadsheetCellComment(
        doc,
        selection,
        { userId: `u${index}`, name: `User ${index}` },
        `Comment ${index}`,
        { createdAt: new Date(Date.UTC(2026, 4, 6, 12, index)) },
      );
    }

    const comments = spreadsheetCommentsForSelection(doc, selection);
    expect(comments).toHaveLength(100);
    expect(comments[0].body).toBe("Comment 2");
    expect(comments[99].body).toBe("Comment 101");
  });
});

function workbook(cellData: Record<string, Record<string, { v: unknown }>>) {
  return {
    id: "workbook-1",
    sheetOrder: ["sheet1"],
    sheets: {
      sheet1: {
        id: "sheet1",
        name: "Sheet1",
        rowCount: 5,
        columnCount: 5,
        cellData,
      },
    },
  };
}
