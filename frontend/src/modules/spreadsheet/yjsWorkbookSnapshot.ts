import type * as Y from "yjs";
import {
  cellKey,
  cloneJson,
  isPlainObject,
  jsonStableStringify,
  numericIndex,
  parseCellKey,
  stringOrFallback,
} from "./yjsWorkbookPrimitives";
import { SHEETS_META_MAP, WORKBOOK_META_MAP } from "./yjsWorkbook-types";

export function syncWorkbookMetadata(
  document: Y.Doc,
  snapshot: Record<string, unknown>,
): void {
  replaceMapEntries(
    document.getMap<unknown>(WORKBOOK_META_MAP),
    Object.entries(workbookMetadataFromSnapshot(snapshot)),
  );
  replaceMapEntries(
    document.getMap<unknown>(SHEETS_META_MAP),
    Object.entries(sheetsMetadataFromSnapshot(snapshot)),
  );
}

export function workbookMetadataFromSnapshot(
  snapshot: Record<string, unknown>,
): Record<string, unknown> {
  const meta = { ...snapshot };
  delete meta.sheets;
  return cloneJson(meta);
}

export function sheetsMetadataFromSnapshot(
  snapshot: Record<string, unknown>,
): Record<string, unknown> {
  const sheets = sheetsFromSnapshot(snapshot);
  return Object.fromEntries(
    Object.entries(sheets).map(([sheetId, sheet]) => {
      const meta = { ...sheet };
      delete meta.cellData;
      return [sheetId, cloneJson(meta)];
    }),
  );
}

export function replaceMapEntries(map: Y.Map<unknown>, entries: [string, unknown][]) {
  for (const key of Array.from(map.keys())) {
    map.delete(key);
  }
  for (const [key, value] of entries) {
    map.set(key, value);
  }
}

export function cellEntriesFromSnapshot(
  snapshot: Record<string, unknown>,
): [string, Record<string, unknown>][] {
  const rows: [string, Record<string, unknown>][] = [];
  for (const [sheetId, sheet] of Object.entries(sheetsFromSnapshot(snapshot))) {
    const cellData = cellDataFromSheet(sheet);
    for (const [rowKey, columns] of Object.entries(cellData)) {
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

export function diffCellMatrix(
  currentSheet: Record<string, unknown>,
  remoteSheet: Record<string, unknown>,
): Record<string, Record<string, unknown | null>> {
  const current = flattenCells(currentSheet);
  const remote = flattenCells(remoteSheet);
  const keys = new Set([...current.keys(), ...remote.keys()]);
  const matrix: Record<string, Record<string, unknown | null>> = {};
  for (const key of keys) {
    const remoteCell = remote.get(key);
    const currentCell = current.get(key);
    if (jsonStableStringify(remoteCell) === jsonStableStringify(currentCell)) {
      continue;
    }
    const parsed = parseCellKey(key);
    if (!parsed) continue;
    const [, row, column] = parsed;
    matrix[String(row)] ??= {};
    matrix[String(row)]![String(column)] = remoteCell
      ? cloneJson(remoteCell)
      : null;
  }
  return matrix;
}

export function flattenCells(
  sheet: Record<string, unknown>,
): Map<string, Record<string, unknown>> {
  const rows = new Map<string, Record<string, unknown>>();
  const cellData = cellDataFromSheet(sheet);
  const sheetId = stringOrFallback(sheet.id, "");
  if (!sheetId) return rows;
  for (const [rowKey, columns] of Object.entries(cellData)) {
    const row = numericIndex(rowKey);
    if (row === null || !isPlainObject(columns)) continue;
    for (const [columnKey, cell] of Object.entries(columns)) {
      const column = numericIndex(columnKey);
      if (column === null || !isPlainObject(cell)) continue;
      rows.set(cellKey(sheetId, row, column), cell);
    }
  }
  return rows;
}

export function cellFromSnapshot(
  snapshot: Record<string, unknown>,
  sheetId: string,
  row: number,
  column: number,
): unknown {
  const sheet = sheetSnapshot(snapshot, sheetId);
  if (!sheet) return null;
  const rowData = cellDataFromSheet(sheet)[String(row)];
  return isPlainObject(rowData) ? rowData[String(column)] : null;
}

export function setWorkbookCell(
  sheet: Record<string, unknown>,
  row: number,
  column: number,
  value: unknown,
) {
  const cellData = isPlainObject(sheet.cellData)
    ? (sheet.cellData as Record<string, unknown>)
    : {};
  const rowKey = String(row);
  const columnKey = String(column);
  const rowData = isPlainObject(cellData[rowKey])
    ? (cellData[rowKey] as Record<string, unknown>)
    : {};
  rowData[columnKey] = cloneJson(value);
  cellData[rowKey] = rowData;
  sheet.cellData = cellData;
}

export function sheetsFromSnapshot(
  snapshot: Record<string, unknown>,
): Record<string, Record<string, unknown>> {
  if (!isPlainObject(snapshot.sheets)) return {};
  return Object.fromEntries(
    Object.entries(snapshot.sheets).filter(
      (entry): entry is [string, Record<string, unknown>] =>
        typeof entry[0] === "string" && isPlainObject(entry[1]),
    ),
  );
}

export function sheetSnapshot(
  snapshot: Record<string, unknown>,
  sheetId: string,
): Record<string, unknown> | null {
  const sheets = sheetsFromSnapshot(snapshot);
  return sheets[sheetId] ? cloneJson(sheets[sheetId]) : null;
}

export function sheetOrderFromSnapshot(snapshot: Record<string, unknown>): string[] {
  const sheets = sheetsFromSnapshot(snapshot);
  const order = Array.isArray(snapshot.sheetOrder)
    ? snapshot.sheetOrder.filter(
        (sheetId): sheetId is string => typeof sheetId === "string",
      )
    : [];
  const ids = [...order, ...Object.keys(sheets)];
  return Array.from(new Set(ids)).filter((sheetId) => Boolean(sheets[sheetId]));
}

export function cellDataFromSheet(
  sheet: Record<string, unknown>,
): Record<string, unknown> {
  return isPlainObject(sheet.cellData)
    ? (sheet.cellData as Record<string, unknown>)
    : {};
}

export function maxCellCoordinates(
  sheet: Record<string, unknown>,
): { row: number; column: number } | null {
  let maxRow = -1;
  let maxColumn = -1;
  const cellData = cellDataFromSheet(sheet);
  for (const [rowKey, columns] of Object.entries(cellData)) {
    const row = numericIndex(rowKey);
    if (row === null || !isPlainObject(columns)) continue;
    for (const columnKey of Object.keys(columns)) {
      const column = numericIndex(columnKey);
      if (column === null) continue;
      maxRow = Math.max(maxRow, row);
      maxColumn = Math.max(maxColumn, column);
    }
  }
  return maxRow >= 0 && maxColumn >= 0
    ? { row: maxRow, column: maxColumn }
    : null;
}

export function orderedSheetIds(
  ydocSheetOrder: unknown,
  sheetsMeta: Record<string, unknown>,
  fallback: Record<string, unknown>,
  cells: Y.Map<unknown>,
): string[] {
  const ids: string[] = [];
  const add = (value: unknown) => {
    if (typeof value !== "string" || ids.includes(value)) return;
    ids.push(value);
  };
  if (Array.isArray(ydocSheetOrder)) {
    ydocSheetOrder.forEach(add);
  }
  Object.keys(sheetsMeta).forEach(add);
  sheetOrderFromSnapshot(fallback).forEach(add);
  for (const key of cells.keys()) {
    const parsed = parseCellKey(key);
    if (parsed) add(parsed[0]);
  }
  return ids;
}

