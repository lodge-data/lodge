import type {
  SpreadsheetCellComment,
  SpreadsheetRealtimeRange,
} from "./yjsWorkbook-types";

export function normalizeRange(value: unknown): SpreadsheetRealtimeRange | null {
  if (!isPlainObject(value)) return null;
  const sheetId = typeof value.sheetId === "string" ? value.sheetId : null;
  const startRow = numericOrNull(value.startRow);
  const startColumn = numericOrNull(value.startColumn);
  const endRow = numericOrNull(value.endRow);
  const endColumn = numericOrNull(value.endColumn);
  if (
    !sheetId ||
    startRow === null ||
    startColumn === null ||
    endRow === null ||
    endColumn === null ||
    startRow < 0 ||
    startColumn < 0
  ) {
    return null;
  }
  return {
    sheetId,
    startRow: Math.min(startRow, endRow),
    endRow: Math.max(startRow, endRow),
    startColumn: Math.min(startColumn, endColumn),
    endColumn: Math.max(startColumn, endColumn),
  };
}

export function matrixValueRange(
  value: unknown,
  sheetId: string,
): SpreadsheetRealtimeRange | null {
  if (!isObjectMatrix(value)) return null;
  let minRow = Number.POSITIVE_INFINITY;
  let maxRow = -1;
  let minColumn = Number.POSITIVE_INFINITY;
  let maxColumn = -1;
  for (const [rowKey, columns] of Object.entries(value)) {
    const row = numericIndex(rowKey);
    if (row === null || !isPlainObject(columns)) continue;
    for (const columnKey of Object.keys(columns)) {
      const column = numericIndex(columnKey);
      if (column === null) continue;
      minRow = Math.min(minRow, row);
      maxRow = Math.max(maxRow, row);
      minColumn = Math.min(minColumn, column);
      maxColumn = Math.max(maxColumn, column);
    }
  }
  if (maxRow < 0 || maxColumn < 0) return null;
  return {
    sheetId,
    startRow: minRow,
    endRow: maxRow,
    startColumn: minColumn,
    endColumn: maxColumn,
  };
}

export function isObjectMatrix(value: unknown): value is Record<string, unknown> {
  if (!isPlainObject(value)) return false;
  const entries = Object.entries(value);
  return (
    entries.length > 0 &&
    entries.every(
      ([rowKey, row]) =>
        numericIndex(rowKey) !== null &&
        isPlainObject(row) &&
        Object.keys(row).every((columnKey) => numericIndex(columnKey) !== null),
    )
  );
}

export function cellKeysFromRanges(ranges: SpreadsheetRealtimeRange[]): string[] {
  const keys = new Set<string>();
  for (const range of ranges) {
    for (let row = range.startRow; row <= range.endRow; row++) {
      for (
        let column = range.startColumn;
        column <= range.endColumn;
        column++
      ) {
        keys.add(cellKey(range.sheetId, row, column));
      }
    }
  }
  return Array.from(keys);
}

export function uniqueEditEventId(): string {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return crypto.randomUUID();
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

export function readSheetId(params: Record<string, unknown>): string | null {
  if (typeof params.subUnitId === "string") return params.subUnitId;
  if (typeof params.sheetId === "string") return params.sheetId;
  if (isPlainObject(params.range) && typeof params.range.sheetId === "string") {
    return params.range.sheetId;
  }
  return null;
}

export function cellKey(sheetId: string, row: number, column: number): string {
  return JSON.stringify([sheetId, row, column]);
}

export function cellCommentKey(comment: SpreadsheetCellComment): string {
  return JSON.stringify([
    comment.sheetId,
    comment.row,
    comment.column,
    comment.id,
  ]);
}

export function parseCellKey(key: string): [string, number, number] | null {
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
    return [parsed[0], parsed[1], parsed[2]];
  } catch {
    return null;
  }
}

export function parseCellCommentKey(
  key: string,
): [string, number, number, string] | null {
  try {
    const parsed = JSON.parse(key);
    if (
      !Array.isArray(parsed) ||
      parsed.length !== 4 ||
      typeof parsed[0] !== "string" ||
      !Number.isInteger(parsed[1]) ||
      !Number.isInteger(parsed[2]) ||
      typeof parsed[3] !== "string"
    ) {
      return null;
    }
    return [parsed[0], parsed[1], parsed[2], parsed[3]];
  } catch {
    return null;
  }
}

export function workbookSnapshot(value: unknown): Record<string, unknown> {
  return isPlainObject(value) ? value : {};
}

export function numericIndex(key: string): number | null {
  const value = Number(key);
  return Number.isInteger(value) && value >= 0 ? value : null;
}

export function numericOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value)
    ? Math.trunc(value)
    : null;
}

export function stringOrFallback(value: unknown, fallback: string): string {
  return typeof value === "string" && value ? value : fallback;
}

export function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function cloneJson<T>(value: T): T {
  if (value === undefined || value === null) return value;
  return JSON.parse(JSON.stringify(value)) as T;
}

export function jsonStableStringify(value: unknown): string {
  return JSON.stringify(value ?? null);
}
