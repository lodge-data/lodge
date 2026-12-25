import * as Y from "yjs";
import { normalizeSpreadsheetWorkbookBounds } from "./workbookSizing";
import {
  CELLS_MAP,
  SHEETS_META_MAP,
  SPREADSHEET_LOCAL_ORIGIN,
  WORKBOOK_META_MAP,
  type UniverApiFacade,
  type UniverWorkbookFacade,
} from "./yjsWorkbook-types";
import {
  cellKey,
  cloneJson,
  isPlainObject,
  normalizeRange,
  numericOrNull,
  parseCellKey,
  stringOrFallback,
  workbookSnapshot,
} from "./yjsWorkbookPrimitives";
import {
  cellEntriesFromSnapshot,
  cellFromSnapshot,
  diffCellMatrix,
  maxCellCoordinates,
  orderedSheetIds,
  setWorkbookCell,
  sheetOrderFromSnapshot,
  sheetSnapshot,
  sheetsFromSnapshot,
  syncWorkbookMetadata,
} from "./yjsWorkbookSnapshot";
import type { SpreadsheetRealtimeRange } from "./yjsWorkbook-types";

export function yDocHasWorkbookState(document: Y.Doc): boolean {
  return (
    document.getMap(WORKBOOK_META_MAP).size > 0 ||
    document.getMap(SHEETS_META_MAP).size > 0 ||
    document.getMap(CELLS_MAP).size > 0
  );
}

export function workbookStateFromYDoc(
  document: Y.Doc,
  fallback: Record<string, unknown>,
): Record<string, unknown> {
  const fallbackSnapshot = cloneJson(fallback);
  const fallbackWorkbookId = stringOrFallback(
    fallbackSnapshot.id,
    "workbook-1",
  );
  if (!yDocHasWorkbookState(document)) {
    return normalizeSpreadsheetWorkbookBounds(
      fallbackSnapshot,
      fallbackWorkbookId,
    );
  }

  const workbookMeta = Object.fromEntries(
    document.getMap<unknown>(WORKBOOK_META_MAP).entries(),
  ) as Record<string, unknown>;
  const sheetsMeta = Object.fromEntries(
    document.getMap<unknown>(SHEETS_META_MAP).entries(),
  ) as Record<string, unknown>;
  const sheetIds = orderedSheetIds(
    workbookMeta.sheetOrder,
    sheetsMeta,
    fallbackSnapshot,
    document.getMap<unknown>(CELLS_MAP),
  );
  const workbook: Record<string, unknown> = {
    ...fallbackSnapshot,
    ...workbookMeta,
    sheetOrder: sheetIds,
    sheets: {},
  };
  const sheets = workbook.sheets as Record<string, Record<string, unknown>>;
  for (const sheetId of sheetIds) {
    const fallbackSheet = sheetSnapshot(fallbackSnapshot, sheetId);
    const meta = isPlainObject(sheetsMeta[sheetId])
      ? cloneJson(sheetsMeta[sheetId] as Record<string, unknown>)
      : {};
    sheets[sheetId] = {
      id: sheetId,
      name: sheetId,
      ...fallbackSheet,
      ...meta,
      cellData: {},
    };
  }

  for (const [key, value] of document.getMap<unknown>(CELLS_MAP).entries()) {
    const parsed = parseCellKey(key);
    if (!parsed || !isPlainObject(value)) continue;
    const [sheetId, row, column] = parsed;
    if (!sheets[sheetId]) {
      sheetIds.push(sheetId);
      sheets[sheetId] = {
        id: sheetId,
        name: sheetId,
        rowCount: row + 1,
        columnCount: column + 1,
        cellData: {},
      };
    }
    setWorkbookCell(sheets[sheetId], row, column, value);
  }
  for (const sheetId of sheetIds) {
    const sheet = sheets[sheetId];
    const max = maxCellCoordinates(sheet);
    if (max) {
      const rowCount = numericOrNull(sheet.rowCount);
      const columnCount = numericOrNull(sheet.columnCount);
      sheet.rowCount = Math.max(rowCount ?? 0, max.row + 1, 1);
      sheet.columnCount = Math.max(columnCount ?? 0, max.column + 1, 1);
    }
  }
  return normalizeSpreadsheetWorkbookBounds(
    workbook,
    stringOrFallback(workbook.id, fallbackWorkbookId),
  );
}

export function syncWorkbookSnapshotToYDoc(
  document: Y.Doc,
  snapshot: Record<string, unknown>,
  options: { replaceCells?: boolean; origin?: string } = {},
): void {
  document.transact(() => {
    syncWorkbookMetadata(document, snapshot);
    const cells = document.getMap<unknown>(CELLS_MAP);
    if (options.replaceCells) {
      for (const key of Array.from(cells.keys())) {
        cells.delete(key);
      }
    }
    for (const [key, value] of cellEntriesFromSnapshot(snapshot)) {
      cells.set(key, cloneJson(value));
    }
  }, options.origin ?? SPREADSHEET_LOCAL_ORIGIN);
}

export function syncWorkbookRangesToYDoc(
  document: Y.Doc,
  snapshot: Record<string, unknown>,
  ranges: SpreadsheetRealtimeRange[],
  origin = SPREADSHEET_LOCAL_ORIGIN,
): void {
  const normalized = ranges
    .map(normalizeRange)
    .filter((range): range is SpreadsheetRealtimeRange => range !== null);
  if (normalized.length === 0) return;

  document.transact(() => {
    syncWorkbookMetadata(document, snapshot);
    const cells = document.getMap<unknown>(CELLS_MAP);
    for (const range of normalized) {
      for (let row = range.startRow; row <= range.endRow; row++) {
        for (
          let column = range.startColumn;
          column <= range.endColumn;
          column++
        ) {
          const cell = cellFromSnapshot(snapshot, range.sheetId, row, column);
          const key = cellKey(range.sheetId, row, column);
          if (isPlainObject(cell)) {
            cells.set(key, cloneJson(cell));
          } else {
            cells.delete(key);
          }
        }
      }
    }
  }, origin);
}

export function applyYDocWorkbookToUniver({
  document,
  workbook,
  univerAPI,
}: {
  document: Y.Doc;
  workbook: UniverWorkbookFacade;
  univerAPI: UniverApiFacade;
}): void {
  if (!yDocHasWorkbookState(document)) return;
  const currentBeforeStructure = workbookSnapshot(workbook.save());
  const remote = workbookStateFromYDoc(document, currentBeforeStructure);
  const remoteSheets = sheetsFromSnapshot(remote);
  const remoteOrder = sheetOrderFromSnapshot(remote);
  if (remoteOrder.length === 0) return;

  for (const [index, sheetId] of remoteOrder.entries()) {
    const remoteSheet = remoteSheets[sheetId];
    if (!remoteSheet) continue;
    const sheetName = stringOrFallback(remoteSheet.name, sheetId);
    const rowCount = Math.max(1, numericOrNull(remoteSheet.rowCount) ?? 1);
    const columnCount = Math.max(
      1,
      numericOrNull(remoteSheet.columnCount) ?? 1,
    );
    let localSheet = workbook.getSheetBySheetId(sheetId);
    if (!localSheet) {
      localSheet = workbook.create(sheetName, rowCount, columnCount, {
        index,
        sheet: cloneJson(remoteSheet),
      });
      continue;
    }
    if (localSheet.getSheetName() !== sheetName) {
      localSheet.setName(sheetName);
    }
    if (localSheet.getMaxRows() !== rowCount) {
      localSheet.setRowCount(rowCount);
    }
    if (localSheet.getMaxColumns() !== columnCount) {
      localSheet.setColumnCount(columnCount);
    }
  }

  for (const localSheet of workbook.getSheets()) {
    const sheetId = localSheet.getSheetId();
    if (remoteSheets[sheetId]) continue;
    if (workbook.getSheets().length <= 1) continue;
    workbook.deleteSheet(sheetId);
  }

  const current = workbookSnapshot(workbook.save());
  const currentSheets = sheetsFromSnapshot(current);
  for (const sheetId of remoteOrder) {
    const remoteSheet = remoteSheets[sheetId];
    const currentSheet = currentSheets[sheetId];
    if (!remoteSheet || !currentSheet) continue;
    const diff = diffCellMatrix(currentSheet, remoteSheet);
    if (Object.keys(diff).length === 0) continue;
    univerAPI.syncExecuteCommand(
      "sheet.command.set-range-values",
      {
        unitId: workbook.getId(),
        subUnitId: sheetId,
        value: diff,
      },
      { fromSpreadsheetRealtime: true },
    );
  }
}
