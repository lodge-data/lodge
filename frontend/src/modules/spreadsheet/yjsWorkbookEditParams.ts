import type { SpreadsheetRealtimeRange } from "./yjsWorkbook-types";
import {
  isPlainObject,
  matrixValueRange,
  normalizeRange,
  numericOrNull,
  readSheetId,
} from "./yjsWorkbookPrimitives";

export function rangesFromSheetEditParams(
  params: unknown,
): SpreadsheetRealtimeRange[] {
  if (!isPlainObject(params)) return [];
  const row = numericOrNull(params.row);
  const column = numericOrNull(params.column);
  const worksheet = params.worksheet;
  const sheetId =
    isPlainObject(worksheet) && typeof worksheet.getSheetId === "function"
      ? String((worksheet.getSheetId as () => string)())
      : null;
  if (!sheetId || row === null || column === null) return [];
  return [
    {
      sheetId,
      startRow: row,
      endRow: row,
      startColumn: column,
      endColumn: column,
    },
  ];
}

export function rangesFromSetRangeValuesCommand(
  params: unknown,
): SpreadsheetRealtimeRange[] {
  if (!isPlainObject(params)) return [];
  const sheetId = readSheetId(params);
  if (!sheetId) return [];
  const ranges = Array.isArray(params.ranges)
    ? params.ranges
    : isPlainObject(params.range)
      ? [params.range]
      : [];
  const normalized = ranges
    .map((range) => normalizeRange({ ...range, sheetId }))
    .filter((range): range is SpreadsheetRealtimeRange => range !== null);
  if (normalized.length > 0) return normalized;

  const matrixRange = matrixValueRange(params.value, sheetId);
  return matrixRange ? [matrixRange] : [];
}
