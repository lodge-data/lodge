import assert from "node:assert/strict";
import test from "node:test";

import * as Y from "yjs";

import {
  normalizeSpreadsheetYDocWorkbook,
  seedSpreadsheetWorkbook,
  spreadsheetWorkbookFromYDoc,
} from "../src/spreadsheetYjs.js";

test("seeding widens legacy workbook bounds", () => {
  const document = new Y.Doc();

  seedSpreadsheetWorkbook(document, {
    id: "workbook-1",
    sheetOrder: ["sheet1"],
    sheets: {
      sheet1: {
        id: "sheet1",
        rowCount: 20,
        columnCount: 7,
        cellData: { 0: { 6: { v: "G" } } },
      },
    },
  });

  const workbook = spreadsheetWorkbookFromYDoc(document);
  const sheet = workbook.sheets.sheet1;
  assert.equal(sheet.rowCount, 1048576);
  assert.equal(sheet.columnCount, 16384);
  assert.equal(sheet.cellData["0"]["6"].v, "G");
});

test("normalizing an existing ydoc updates cached sheet metadata", () => {
  const document = new Y.Doc();

  document.getMap("spreadsheet.workbookMeta").set("sheetOrder", ["sheet1"]);
  document.getMap("spreadsheet.sheetsMeta").set("sheet1", {
    id: "sheet1",
    rowCount: 20,
    columnCount: 7,
  });

  normalizeSpreadsheetYDocWorkbook(document);

  const workbook = spreadsheetWorkbookFromYDoc(document);
  const sheet = workbook.sheets.sheet1;
  assert.equal(sheet.rowCount, 1048576);
  assert.equal(sheet.columnCount, 16384);
});

test("seeding caps impossible legacy workbook bounds", () => {
  const document = new Y.Doc();

  seedSpreadsheetWorkbook(document, {
    sheetOrder: ["sheet1"],
    sheets: {
      sheet1: {
        id: "sheet1",
        rowCount: 1048577,
        columnCount: 16385,
        cellData: {
          0: { 0: { v: "kept" } },
          1048576: { 0: { v: "too low" } },
          1: { 16384: { v: "too wide" } },
        },
      },
    },
  });

  const workbook = spreadsheetWorkbookFromYDoc(document);
  const sheet = workbook.sheets.sheet1;
  assert.equal(sheet.rowCount, 1048576);
  assert.equal(sheet.columnCount, 16384);
  assert.deepEqual(sheet.cellData, { 0: { 0: { v: "kept" } } });
});
