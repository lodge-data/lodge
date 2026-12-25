import type * as Y from "yjs";
import {
  CELL_EDIT_HISTORY_MAP,
  MAX_CELL_HISTORY_RECORDS,
  SPREADSHEET_LOCAL_ORIGIN,
  type SpreadsheetCellEditRecord,
  type SpreadsheetEditHistoryActor,
  type SpreadsheetRealtimeRange,
} from "./yjsWorkbook-types";
import {
  cellKeysFromRanges,
  isPlainObject,
  normalizeRange,
  numericOrNull,
  parseCellKey,
  uniqueEditEventId,
} from "./yjsWorkbookPrimitives";

export function recordSpreadsheetCellEditHistory(
  document: Y.Doc,
  ranges: SpreadsheetRealtimeRange[],
  actor: SpreadsheetEditHistoryActor,
  options: { editedAt?: Date; origin?: string } = {},
): void {
  const normalized = ranges
    .map(normalizeRange)
    .filter((range): range is SpreadsheetRealtimeRange => range !== null);
  if (normalized.length === 0) return;

  const history = document.getMap<unknown>(CELL_EDIT_HISTORY_MAP);
  const editedAt = (options.editedAt ?? new Date()).toISOString();
  const eventId = uniqueEditEventId();
  let index = 0;
  document.transact(() => {
    for (const key of cellKeysFromRanges(normalized)) {
      const parsed = parseCellKey(key);
      if (!parsed) continue;
      const [sheetId, row, column] = parsed;
      const record: SpreadsheetCellEditRecord = {
        id: `${eventId}:${index++}`,
        sheetId,
        row,
        column,
        userId: actor.userId,
        userName: actor.name,
        editedAt,
      };
      history.set(
        key,
        [record, ...spreadsheetCellHistoryFromValue(history.get(key))].slice(
          0,
          MAX_CELL_HISTORY_RECORDS,
        ),
      );
    }
  }, options.origin ?? SPREADSHEET_LOCAL_ORIGIN);
}

export function spreadsheetEditHistoryForSelection(
  document: Y.Doc,
  selection: SpreadsheetRealtimeRange | null,
  limit = MAX_CELL_HISTORY_RECORDS,
): SpreadsheetCellEditRecord[] {
  const normalized = normalizeRange(selection);
  if (!normalized) return [];
  const history = document.getMap<unknown>(CELL_EDIT_HISTORY_MAP);
  const records: SpreadsheetCellEditRecord[] = [];
  for (const key of cellKeysFromRanges([normalized])) {
    records.push(...spreadsheetCellHistoryFromValue(history.get(key)));
  }
  return records
    .sort((left, right) => right.editedAt.localeCompare(left.editedAt))
    .slice(0, limit);
}

export function observeSpreadsheetEditHistory(
  document: Y.Doc,
  listener: () => void,
): () => void {
  const history = document.getMap<unknown>(CELL_EDIT_HISTORY_MAP);
  history.observe(listener);
  return () => history.unobserve(listener);
}

function spreadsheetCellHistoryFromValue(
  value: unknown,
): SpreadsheetCellEditRecord[] {
  if (!Array.isArray(value)) return [];
  return value
    .map(normalizeSpreadsheetCellEditRecord)
    .filter((record): record is SpreadsheetCellEditRecord => record !== null);
}

function normalizeSpreadsheetCellEditRecord(
  value: unknown,
): SpreadsheetCellEditRecord | null {
  if (!isPlainObject(value)) return null;
  const sheetId = typeof value.sheetId === "string" ? value.sheetId : null;
  const row = numericOrNull(value.row);
  const column = numericOrNull(value.column);
  const id = typeof value.id === "string" ? value.id : null;
  const userId = typeof value.userId === "string" ? value.userId : null;
  const userName = typeof value.userName === "string" ? value.userName : null;
  const editedAt = typeof value.editedAt === "string" ? value.editedAt : null;
  if (
    !id ||
    !sheetId ||
    row === null ||
    column === null ||
    row < 0 ||
    column < 0 ||
    !userId ||
    !userName ||
    !editedAt
  ) {
    return null;
  }
  return { id, sheetId, row, column, userId, userName, editedAt };
}
