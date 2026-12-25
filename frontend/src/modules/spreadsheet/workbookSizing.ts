import { sizeSheetToContent } from "./workbookContentSizing";
import { defineSourceText } from "@/lib/i18n";
export const SPREADSHEET_DEFAULT_ROW_COUNT = 1048576;
export const SPREADSHEET_DEFAULT_COLUMN_COUNT = 16384;

const DEFAULT_SHEET_ID = "sheet1";

export function normalizeSpreadsheetWorkbookBounds(
  stateJson: Record<string, unknown>,
  fallbackWorkbookId: string,
): Record<string, unknown> {
  const state = { ...stateJson };
  const sheets = isRecord(state.sheets) ? state.sheets : null;

  if (!sheets || Object.keys(sheets).length === 0) {
    return {
      ...state,
      id: typeof state.id === "string" ? state.id : fallbackWorkbookId,
      sheetOrder: [DEFAULT_SHEET_ID],
      sheets: {
        [DEFAULT_SHEET_ID]: {
          id: DEFAULT_SHEET_ID,
          name: defineSourceText("Sheet1"),
          rowCount: SPREADSHEET_DEFAULT_ROW_COUNT,
          columnCount: SPREADSHEET_DEFAULT_COLUMN_COUNT,
          cellData: {},
        },
      },
    };
  }

  const normalizedSheets: Record<string, Record<string, unknown>> = {};
  for (const [sheetId, rawSheet] of Object.entries(sheets)) {
    if (!isRecord(rawSheet)) continue;
    normalizedSheets[sheetId] = sizeSheetToContent(
      {
        ...rawSheet,
        id: typeof rawSheet.id === "string" ? rawSheet.id : sheetId,
        rowCount: SPREADSHEET_DEFAULT_ROW_COUNT,
        columnCount: SPREADSHEET_DEFAULT_COLUMN_COUNT,
        cellData: trimCellDataToBounds(rawSheet.cellData),
      },
      isRecord(state.styles) ? state.styles : {},
    );
  }

  if (Object.keys(normalizedSheets).length === 0) {
    return normalizeSpreadsheetWorkbookBounds({}, fallbackWorkbookId);
  }

  const orderedSheetIds = sheetOrder(state.sheetOrder, normalizedSheets);
  return {
    ...state,
    id: typeof state.id === "string" ? state.id : fallbackWorkbookId,
    sheetOrder: orderedSheetIds,
    sheets: normalizedSheets,
  };
}

function sheetOrder(
  rawOrder: unknown,
  sheets: Record<string, Record<string, unknown>>,
): string[] {
  const ordered = Array.isArray(rawOrder)
    ? rawOrder.map(String).filter((sheetId) => sheetId in sheets)
    : [];
  for (const sheetId of Object.keys(sheets)) {
    if (!ordered.includes(sheetId)) ordered.push(sheetId);
  }
  return ordered;
}

function trimCellDataToBounds(cellData: unknown): Record<string, unknown> {
  if (!isRecord(cellData)) return {};
  const trimmed: Record<string, unknown> = {};
  for (const [rowKey, rowValue] of Object.entries(cellData)) {
    const row = nonnegativeInteger(rowKey);
    if (
      row === null ||
      row >= SPREADSHEET_DEFAULT_ROW_COUNT ||
      !isRecord(rowValue)
    ) {
      continue;
    }
    const trimmedRow: Record<string, unknown> = {};
    for (const [columnKey, cell] of Object.entries(rowValue)) {
      const column = nonnegativeInteger(columnKey);
      if (column !== null && column < SPREADSHEET_DEFAULT_COLUMN_COUNT) {
        trimmedRow[columnKey] = cell;
      }
    }
    if (Object.keys(trimmedRow).length > 0) {
      trimmed[rowKey] = trimmedRow;
    }
  }
  return trimmed;
}

function nonnegativeInteger(value: unknown): number | null {
  if (!/^\d+$/.test(String(value))) return null;
  const parsed = Number.parseInt(String(value), 10);
  return Number.isInteger(parsed) && parsed >= 0 ? parsed : null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
