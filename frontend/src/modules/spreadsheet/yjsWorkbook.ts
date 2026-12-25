/**
 * Yjs <-> Univer workbook binding, split into cohesive modules:
 *  - ``yjsWorkbook-types``: shared constants, types, and Univer facade
 *    interfaces.
 *  - ``yjsWorkbookPrimitives``: pure key/range/JSON helpers with no
 *    Y.Doc dependency.
 *  - ``yjsWorkbookSnapshot``: workbook-snapshot shape helpers used by
 *    the state sync below.
 *  - ``yjsWorkbookState``: the core Y.Doc <-> workbook-state sync
 *    (``workbookStateFromYDoc``, ``syncWorkbook*ToYDoc``,
 *    ``applyYDocWorkbookToUniver``).
 *  - ``yjsWorkbookHistory`` / ``yjsWorkbookComments``: per-cell edit
 *    history and comment threads, each backed by their own Y.Map.
 *  - ``yjsWorkbookEditParams``: Univer command-params -> realtime
 *    range extraction.
 *
 * This file re-exports the public surface so existing imports of
 * ``./yjsWorkbook`` keep working unchanged.
 */

export {
  WORKBOOK_META_MAP,
  SHEETS_META_MAP,
  CELLS_MAP,
  CELL_EDIT_HISTORY_MAP,
  CELL_COMMENTS_MAP,
  SPREADSHEET_LOCAL_ORIGIN,
  type SpreadsheetRealtimeRange,
  type SpreadsheetEditHistoryActor,
  type SpreadsheetCellEditRecord,
  type SpreadsheetCellComment,
} from "./yjsWorkbook-types";

export {
  yDocHasWorkbookState,
  workbookStateFromYDoc,
  syncWorkbookSnapshotToYDoc,
  syncWorkbookRangesToYDoc,
  applyYDocWorkbookToUniver,
} from "./yjsWorkbookState";

export {
  recordSpreadsheetCellEditHistory,
  spreadsheetEditHistoryForSelection,
  observeSpreadsheetEditHistory,
} from "./yjsWorkbookHistory";

export {
  addSpreadsheetCellComment,
  spreadsheetCommentsForSelection,
  observeSpreadsheetCellComments,
} from "./yjsWorkbookComments";

export {
  rangesFromSheetEditParams,
  rangesFromSetRangeValuesCommand,
} from "./yjsWorkbookEditParams";
