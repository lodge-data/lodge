import {
  SPREADSHEET_DEFAULT_COLUMN_COUNT,
  SPREADSHEET_DEFAULT_ROW_COUNT,
} from "./workbookSizing";

export const SHEET_ID = "sheet1";

export interface TablePage {
  columns: string[];
  rows: Record<string, unknown>[];
  total_rows: number;
  offset: number;
  has_more: boolean;
}

export interface TableShape {
  name: string;
  columns: string[];
  totalRows: number;
  firstPage: TablePage | null;
}

export function headerSnapshot(shape: TableShape): Record<string, unknown> {
  const header: Record<string, { v: string }> = {};
  shape.columns.forEach((name, colIdx) => {
    header[String(colIdx)] = { v: name };
  });
  return {
    id: "server-backed-workbook",
    name: shape.name,
    sheetOrder: [SHEET_ID],
    sheets: {
      [SHEET_ID]: {
        id: SHEET_ID,
        name: shape.name || "Sheet1",
        // Exact bounds so end-of-sheet navigation lands on the table's last
        // row, clamped to the engine's maximum grid.
        rowCount: Math.min(shape.totalRows + 1, SPREADSHEET_DEFAULT_ROW_COUNT),
        columnCount: Math.min(
          shape.columns.length,
          SPREADSHEET_DEFAULT_COLUMN_COUNT,
        ),
        cellData: { "0": header },
      },
    },
  };
}

// Minimal structural views of the lazily imported Univer facade objects.
// `ReadOnlyWorkbookView` hands them over as `unknown`; these interfaces
// name only the members this loader touches.
interface UniverSheetLike {
  getVisibleRange(): { startRow: number; endRow: number } | null;
  getRange(
    row: number,
    column: number,
    rows: number,
    columns: number,
  ): { activate(): unknown };
  scrollToCell(row: number, column: number, duration?: number): unknown;
}
export interface UniverWorkbookLike {
  getActiveSheet(): UniverSheetLike | null;
}
export interface UniverApiLike {
  addEvent(
    event: string,
    callback: (event: { stage?: number }) => void,
  ): { dispose: () => void } | undefined;
  Event: Record<string, string>;
  Enum: { LifecycleStages: { Rendered: number } };
  getCurrentLifecycleStage(): number;
}
