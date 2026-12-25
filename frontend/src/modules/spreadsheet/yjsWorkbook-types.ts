export const WORKBOOK_META_MAP = "spreadsheet.workbookMeta";
export const SHEETS_META_MAP = "spreadsheet.sheetsMeta";
export const CELLS_MAP = "spreadsheet.cells";
export const CELL_EDIT_HISTORY_MAP = "spreadsheet.cellEditHistory";
export const CELL_COMMENTS_MAP = "spreadsheet.cellComments";
export const SPREADSHEET_LOCAL_ORIGIN = "spreadsheet-local";

export const MAX_CELL_HISTORY_RECORDS = 20;
export const MAX_CELL_COMMENTS = 100;
export const MAX_COMMENT_BODY_LENGTH = 2000;

export interface SpreadsheetRealtimeRange {
  sheetId: string;
  startRow: number;
  startColumn: number;
  endRow: number;
  endColumn: number;
}

export interface SpreadsheetEditHistoryActor {
  userId: string;
  name: string;
}

export interface SpreadsheetCellEditRecord {
  id: string;
  sheetId: string;
  row: number;
  column: number;
  userId: string;
  userName: string;
  editedAt: string;
}

export interface SpreadsheetCellComment {
  id: string;
  sheetId: string;
  row: number;
  column: number;
  userId: string;
  userName: string;
  body: string;
  mentions: string[];
  createdAt: string;
}

export interface UniverWorkbookFacade {
  getId: () => string;
  save: () => unknown;
  getSheets: () => UniverWorksheetFacade[];
  getActiveSheet: () => UniverWorksheetFacade | null;
  getSheetBySheetId: (sheetId: string) => UniverWorksheetFacade | null;
  create: (
    name: string,
    rows: number,
    columns: number,
    options?: { index?: number; sheet?: Record<string, unknown> },
  ) => UniverWorksheetFacade;
  deleteSheet: (sheet: string) => boolean;
}

export interface UniverWorksheetFacade {
  getSheetId: () => string;
  getSheetName: () => string;
  setName: (name: string) => UniverWorksheetFacade;
  getMaxRows: () => number;
  getMaxColumns: () => number;
  setRowCount: (rows: number) => UniverWorksheetFacade;
  setColumnCount: (columns: number) => UniverWorksheetFacade;
}

export interface UniverApiFacade {
  syncExecuteCommand: <P extends object = object, R = unknown>(
    id: string,
    params?: P,
    options?: Record<string, string | number | boolean | undefined>,
  ) => R;
}
