import type { SpreadsheetPresenceSelection } from "./useSpreadsheetPresence";

const CELL_REF_RE = /^([A-Z]{1,3})([1-9][0-9]{0,6})$/;

export function spreadsheetSelectionFromLocator(
  snapshot: Record<string, unknown>,
  kind: "spreadsheet_workspace" | "datatable",
  locator: Record<string, unknown>,
  boundColumnCount: number | null,
): SpreadsheetPresenceSelection | null {
  if (kind === "datatable") {
    const sheetId = firstSheetId(snapshot);
    if (!sheetId) return null;
    const rowRange = datatableRowRange(locator, snapshot);
    if (!rowRange) return null;
    return {
      sheetId,
      startRow: rowRange[0],
      endRow: rowRange[1],
      startColumn: 0,
      endColumn: Math.max(0, (boundColumnCount ?? 1) - 1),
    };
  }
  const sheetId = sheetIdForLocator(snapshot, locator);
  if (!sheetId) return null;
  const rowRange = datatableRowRange(locator, snapshot);
  if (rowRange) {
    return {
      sheetId,
      startRow: rowRange[0],
      endRow: rowRange[1],
      startColumn: 0,
      endColumn: Math.max(
        0,
        (locatorColumnCount(locator) ?? boundColumnCount ?? 1) - 1,
      ),
    };
  }
  const range = spreadsheetCellRange(locator);
  if (!range) return null;
  return { sheetId, ...range };
}

function locatorColumnCount(locator: Record<string, unknown>): number | null {
  const columns = locator.columns;
  if (!Array.isArray(columns)) return null;
  const count = columns.filter(
    (value): value is string => typeof value === "string" && value.length > 0,
  ).length;
  return count > 0 ? count : null;
}

function datatableRowRange(
  locator: Record<string, unknown>,
  snapshot?: Record<string, unknown>,
): [number, number] | null {
  const byStableRowIds = datatableRowRangeFromWorkbookRowIds(locator, snapshot);
  if (byStableRowIds) return byStableRowIds;
  const rowRange = locator.row_range;
  if (
    Array.isArray(rowRange) &&
    rowRange.length === 2 &&
    typeof rowRange[0] === "number" &&
    typeof rowRange[1] === "number"
  ) {
    const start = Math.max(0, Math.floor(rowRange[0]) - 1);
    const end = Math.max(start, Math.floor(rowRange[1]));
    return [start, end];
  }
  const rowIds = locator.row_ids;
  if (!Array.isArray(rowIds) || rowIds.length === 0) return null;
  const parsed = rowIds
    .filter(
      (value): value is number =>
        typeof value === "number" && Number.isFinite(value),
    )
    .map((value) => Math.max(0, Math.floor(value) - 1));
  if (parsed.length === 0) return null;
  return [Math.min(...parsed), Math.max(...parsed)];
}

function datatableRowRangeFromWorkbookRowIds(
  locator: Record<string, unknown>,
  snapshot: Record<string, unknown> | undefined,
): [number, number] | null {
  if (!snapshot) return null;
  const workbookRowIds = workbookDataTableRowIds(snapshot);
  if (!workbookRowIds.length) return null;

  const candidates = new Set<string>();
  const rowKey = typeof locator.row_key === "string" ? locator.row_key : null;
  if (rowKey) candidates.add(rowKey);
  const identity = isPlainObject(locator.identity) ? locator.identity : null;
  const rawIdentityRowNumber = identity?.row_number;
  if (
    typeof rawIdentityRowNumber === "number" &&
    Number.isFinite(rawIdentityRowNumber)
  ) {
    candidates.add(`row:${Math.max(0, Math.floor(rawIdentityRowNumber) - 1)}`);
  }
  const rowIds = Array.isArray(locator.row_ids) ? locator.row_ids : [];
  for (const value of rowIds) {
    if (typeof value === "number" && Number.isFinite(value)) {
      candidates.add(`row:${Math.max(0, Math.floor(value) - 1)}`);
    }
    if (typeof value === "string" && value.length > 0) {
      candidates.add(value);
    }
  }

  const indices: number[] = [];
  for (const candidate of candidates) {
    const dataIndex = workbookRowIds.indexOf(candidate);
    if (dataIndex >= 0) indices.push(dataIndex + 1);
  }
  if (!indices.length) return null;
  return [Math.min(...indices), Math.max(...indices)];
}

function workbookDataTableRowIds(snapshot: Record<string, unknown>): string[] {
  const custom = isPlainObject(snapshot.custom) ? snapshot.custom : null;
  const lodge = custom && isPlainObject(custom.lodge) ? custom.lodge : null;
  const rowIds = Array.isArray(lodge?.row_ids) ? lodge.row_ids : [];
  return rowIds.filter(
    (value): value is string => typeof value === "string" && value.length > 0,
  );
}

function spreadsheetCellRange(
  locator: Record<string, unknown>,
): Omit<SpreadsheetPresenceSelection, "sheetId"> | null {
  const range = typeof locator.range === "string" ? locator.range : null;
  if (range) {
    const [startRaw, endRaw] = range.split(":");
    const start = parseCellRef(startRaw);
    const end = parseCellRef(endRaw);
    if (start && end) {
      return {
        startRow: Math.min(start.row, end.row),
        endRow: Math.max(start.row, end.row),
        startColumn: Math.min(start.column, end.column),
        endColumn: Math.max(start.column, end.column),
      };
    }
  }
  const cells = locator.cell_addresses;
  if (Array.isArray(cells)) {
    const parsed = cells
      .filter((value): value is string => typeof value === "string")
      .map(parseCellRef)
      .filter(
        (value): value is { row: number; column: number } => value !== null,
      );
    if (parsed.length > 0) {
      return {
        startRow: Math.min(...parsed.map((value) => value.row)),
        endRow: Math.max(...parsed.map((value) => value.row)),
        startColumn: Math.min(...parsed.map((value) => value.column)),
        endColumn: Math.max(...parsed.map((value) => value.column)),
      };
    }
  }
  return null;
}

function parseCellRef(
  raw: string | undefined,
): { row: number; column: number } | null {
  if (!raw) return null;
  const match = CELL_REF_RE.exec(raw);
  if (!match) return null;
  return {
    column: columnLettersToIndex(match[1]),
    row: Number(match[2]) - 1,
  };
}

function columnLettersToIndex(letters: string): number {
  let value = 0;
  for (const ch of letters) {
    value = value * 26 + (ch.charCodeAt(0) - 64);
  }
  return value - 1;
}

function firstSheetId(snapshot: Record<string, unknown>): string | null {
  const sheets = snapshotSheets(snapshot);
  return Object.keys(sheets)[0] ?? null;
}

function sheetIdForLocator(
  snapshot: Record<string, unknown>,
  locator: Record<string, unknown>,
): string | null {
  const sheet = typeof locator.sheet === "string" ? locator.sheet : null;
  const sheets = snapshotSheets(snapshot);
  if (!sheet) return firstSheetId(snapshot);
  if (sheets[sheet]) return sheet;
  for (const [id, value] of Object.entries(sheets)) {
    if (
      value &&
      typeof value === "object" &&
      (value as { name?: unknown }).name === sheet
    ) {
      return id;
    }
  }
  return null;
}

function snapshotSheets(
  snapshot: Record<string, unknown>,
): Record<string, unknown> {
  const sheets = snapshot.sheets;
  return sheets && typeof sheets === "object"
    ? (sheets as Record<string, unknown>)
    : {};
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
