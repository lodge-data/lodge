const WORKBOOK_META_MAP = "spreadsheet.workbookMeta";
const SHEETS_META_MAP = "spreadsheet.sheetsMeta";
const CELLS_MAP = "spreadsheet.cells";
const DEFAULT_WORKSHEET_ROW_COUNT = 1048576;
const DEFAULT_WORKSHEET_COLUMN_COUNT = 16384;
const DEFAULT_SHEET_ID = "sheet1";

export { CELLS_MAP, SHEETS_META_MAP, WORKBOOK_META_MAP };

export function seedSpreadsheetWorkbook(document, workbookState) {
  if (!isPlainObject(workbookState)) return;
  const normalized = normalizeWorkbookState(workbookState);
  document.transact(() => {
    replaceMapEntries(
      document.getMap(WORKBOOK_META_MAP),
      Object.entries(workbookMetadataFromState(normalized)),
    );
    replaceMapEntries(
      document.getMap(SHEETS_META_MAP),
      Object.entries(sheetsMetadataFromState(normalized)),
    );
    replaceMapEntries(
      document.getMap(CELLS_MAP),
      cellsFromWorkbookState(normalized),
    );
  }, "spreadsheet-seed");
}

export function spreadsheetWorkbookFromYDoc(document) {
  const workbookMeta = Object.fromEntries(
    document.getMap(WORKBOOK_META_MAP).entries(),
  );
  const sheetsMeta = Object.fromEntries(
    document.getMap(SHEETS_META_MAP).entries(),
  );
  const cells = document.getMap(CELLS_MAP);
  const sheetIds = orderedSheetIds(workbookMeta.sheetOrder, sheetsMeta);
  const workbook = {
    ...workbookMeta,
    sheetOrder: sheetIds,
    sheets: {},
  };
  for (const sheetId of sheetIds) {
    workbook.sheets[sheetId] = {
      id: sheetId,
      name: sheetId,
      ...(isPlainObject(sheetsMeta[sheetId]) ? sheetsMeta[sheetId] : {}),
      cellData: {},
    };
  }
  for (const [key, cell] of cells.entries()) {
    const parsed = parseCellKey(key);
    if (!parsed || !isPlainObject(cell)) continue;
    const [sheetId, row, column] = parsed;
    if (!workbook.sheets[sheetId]) {
      workbook.sheetOrder.push(sheetId);
      workbook.sheets[sheetId] = {
        id: sheetId,
        name: sheetId,
        cellData: {},
      };
    }
    const sheet = workbook.sheets[sheetId];
    const rowKey = String(row);
    const columnKey = String(column);
    if (!isPlainObject(sheet.cellData[rowKey])) {
      sheet.cellData[rowKey] = {};
    }
    sheet.cellData[rowKey][columnKey] = cell;
  }
  return normalizeWorkbookState(workbook);
}

export function spreadsheetYDocHasWorkbook(document) {
  return (
    document.getMap(WORKBOOK_META_MAP).size > 0 ||
    document.getMap(SHEETS_META_MAP).size > 0 ||
    document.getMap(CELLS_MAP).size > 0
  );
}

export function normalizeSpreadsheetYDocWorkbook(document) {
  if (!spreadsheetYDocHasWorkbook(document)) return;
  seedSpreadsheetWorkbook(document, spreadsheetWorkbookFromYDoc(document));
}

function normalizeWorkbookState(workbookState) {
  const state = { ...workbookState };
  const sheets = isPlainObject(state.sheets) ? state.sheets : {};
  const normalizedSheets = {};
  for (const [sheetId, rawSheet] of Object.entries(sheets)) {
    if (!isPlainObject(rawSheet)) continue;
    normalizedSheets[sheetId] = {
      ...rawSheet,
      id: typeof rawSheet.id === "string" ? rawSheet.id : sheetId,
      rowCount: DEFAULT_WORKSHEET_ROW_COUNT,
      columnCount: DEFAULT_WORKSHEET_COLUMN_COUNT,
      cellData: trimCellDataToBounds(rawSheet.cellData),
    };
  }

  if (Object.keys(normalizedSheets).length === 0) {
    return {
      ...state,
      sheetOrder: [DEFAULT_SHEET_ID],
      sheets: {
        [DEFAULT_SHEET_ID]: {
          id: DEFAULT_SHEET_ID,
          name: "Sheet1",
          rowCount: DEFAULT_WORKSHEET_ROW_COUNT,
          columnCount: DEFAULT_WORKSHEET_COLUMN_COUNT,
          cellData: {},
        },
      },
    };
  }

  return {
    ...state,
    sheetOrder: orderedSheetIds(state.sheetOrder, normalizedSheets),
    sheets: normalizedSheets,
  };
}

function trimCellDataToBounds(cellData) {
  if (!isPlainObject(cellData)) return {};
  const trimmed = {};
  for (const [rowKey, rowValue] of Object.entries(cellData)) {
    const row = numericIndex(rowKey);
    if (
      row === null ||
      row >= DEFAULT_WORKSHEET_ROW_COUNT ||
      !isPlainObject(rowValue)
    ) {
      continue;
    }
    const trimmedRow = {};
    for (const [columnKey, cell] of Object.entries(rowValue)) {
      const column = numericIndex(columnKey);
      if (column !== null && column < DEFAULT_WORKSHEET_COLUMN_COUNT) {
        trimmedRow[columnKey] = cell;
      }
    }
    if (Object.keys(trimmedRow).length > 0) {
      trimmed[rowKey] = trimmedRow;
    }
  }
  return trimmed;
}

function workbookMetadataFromState(workbookState) {
  const meta = { ...workbookState };
  delete meta.sheets;
  return meta;
}

function sheetsMetadataFromState(workbookState) {
  if (!isPlainObject(workbookState.sheets)) return {};
  return Object.fromEntries(
    Object.entries(workbookState.sheets)
      .filter(
        ([sheetId, sheet]) =>
          typeof sheetId === "string" && isPlainObject(sheet),
      )
      .map(([sheetId, sheet]) => {
        const meta = { ...sheet };
        delete meta.cellData;
        return [sheetId, meta];
      }),
  );
}

function cellsFromWorkbookState(workbookState) {
  if (!isPlainObject(workbookState.sheets)) return [];
  const rows = [];
  for (const [sheetId, sheet] of Object.entries(workbookState.sheets)) {
    if (!isPlainObject(sheet) || !isPlainObject(sheet.cellData)) continue;
    for (const [rowKey, columns] of Object.entries(sheet.cellData)) {
      const row = numericIndex(rowKey);
      if (row === null || !isPlainObject(columns)) continue;
      for (const [columnKey, cell] of Object.entries(columns)) {
        const column = numericIndex(columnKey);
        if (column === null || !isPlainObject(cell)) continue;
        rows.push([cellKey(sheetId, row, column), cell]);
      }
    }
  }
  return rows;
}

function orderedSheetIds(sheetOrder, sheetsMeta) {
  const ids = [];
  const seen = new Set();
  if (Array.isArray(sheetOrder)) {
    for (const sheetId of sheetOrder) {
      if (typeof sheetId !== "string" || seen.has(sheetId)) continue;
      seen.add(sheetId);
      ids.push(sheetId);
    }
  }
  for (const sheetId of Object.keys(sheetsMeta)) {
    if (seen.has(sheetId)) continue;
    seen.add(sheetId);
    ids.push(sheetId);
  }
  return ids;
}

function replaceMapEntries(map, entries) {
  for (const key of Array.from(map.keys())) {
    map.delete(key);
  }
  for (const [key, value] of entries) {
    map.set(key, value);
  }
}

function cellKey(sheetId, row, column) {
  return JSON.stringify([String(sheetId), row, column]);
}

function parseCellKey(key) {
  try {
    const parsed = JSON.parse(key);
    if (
      !Array.isArray(parsed) ||
      parsed.length !== 3 ||
      typeof parsed[0] !== "string" ||
      !Number.isInteger(parsed[1]) ||
      !Number.isInteger(parsed[2])
    ) {
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

function numericIndex(key) {
  const value = Number(key);
  return Number.isInteger(value) && value >= 0 ? value : null;
}

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
