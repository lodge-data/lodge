import {
  formatSpreadsheetSelection,
  spreadsheetSelectionFromPresenceActivity,
  type SpreadsheetPresencePeer,
  type SpreadsheetPresenceSelection,
} from "./presenceOverlay";
import type {
  SpreadsheetCellComment,
  SpreadsheetCellEditRecord,
} from "./yjsWorkbook";
import { isPlainObject } from "./spreadsheetPrimitiveUtils";
import { defineSourceText, getActiveLocale } from "@/lib/i18n";

export function editHistorySignature(
  snapshot: Record<string, unknown>,
  ranges: SpreadsheetPresenceSelection[],
): string | null {
  if (ranges.length === 0) return null;
  return JSON.stringify(
    ranges.flatMap((range) =>
      cellsInRange(range).map(({ row, column }) => [
        range.sheetId,
        row,
        column,
        workbookCellForSignature(snapshot, range.sheetId, row, column),
      ]),
    ),
  );
}

function cellsInRange(
  range: SpreadsheetPresenceSelection,
): { row: number; column: number }[] {
  const cells: { row: number; column: number }[] = [];
  for (let row = range.startRow; row <= range.endRow; row++) {
    for (let column = range.startColumn; column <= range.endColumn; column++) {
      cells.push({ row, column });
    }
  }
  return cells;
}

function workbookCellForSignature(
  snapshot: Record<string, unknown>,
  sheetId: string,
  row: number,
  column: number,
): unknown {
  const sheets = isPlainObject(snapshot.sheets) ? snapshot.sheets : {};
  const sheet = isPlainObject(sheets[sheetId]) ? sheets[sheetId] : {};
  const cellData = isPlainObject(sheet.cellData) ? sheet.cellData : {};
  const rowData = isPlainObject(cellData[String(row)])
    ? cellData[String(row)]
    : {};
  return isPlainObject(rowData) ? (rowData[String(column)] ?? null) : null;
}

export function samePeerList(
  left: SpreadsheetPresencePeer[],
  right: SpreadsheetPresencePeer[],
): boolean {
  return (
    left.length === right.length &&
    left.every((peer, index) => peer.clientId === right[index]?.clientId)
  );
}

export function sameEditHistory(
  left: SpreadsheetCellEditRecord[],
  right: SpreadsheetCellEditRecord[],
): boolean {
  return (
    left.length === right.length &&
    left.every((record, index) => record.id === right[index]?.id)
  );
}

export function sameComments(
  left: SpreadsheetCellComment[],
  right: SpreadsheetCellComment[],
): boolean {
  return (
    left.length === right.length &&
    left.every((comment, index) => comment.id === right[index]?.id)
  );
}

export function sameSpreadsheetSelection(
  left: SpreadsheetPresenceSelection | null,
  right: SpreadsheetPresenceSelection | null,
): boolean {
  if (!left || !right) return left === right;
  return (
    left.sheetId === right.sheetId &&
    left.startRow === right.startRow &&
    left.endRow === right.endRow &&
    left.startColumn === right.startColumn &&
    left.endColumn === right.endColumn
  );
}

export function formatEditingConflict(
  peers: SpreadsheetPresencePeer[],
): string {
  const visiblePeers = peers.slice(0, 2);
  const names = visiblePeers.map((peer) => {
    const selection = spreadsheetSelectionFromPresenceActivity(peer.activity);
    return selection
      ? `${peer.name} editing ${formatSpreadsheetSelection(selection)}`
      : peer.name;
  });
  const overflow = peers.length - visiblePeers.length;
  return overflow > 0
    ? `${names.join(", ")} and ${overflow} more`
    : names.join(", ");
}

export function formatEditAttributionSummary(
  record: SpreadsheetCellEditRecord,
): string {
  const selection = {
    sheetId: record.sheetId,
    startRow: record.row,
    startColumn: record.column,
    endRow: record.row,
    endColumn: record.column,
  };
  return defineSourceText("{value0} edited by {value1} {value2}", { value0: formatSpreadsheetSelection(selection), value1: record.userName, value2: formatEditHistoryTimestamp(record.editedAt) });
}

export function formatEditHistoryTimestamp(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat(getActiveLocale(), {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(date);
}

export function formatCommentTimestamp(value: string): string {
  return formatEditHistoryTimestamp(value);
}

export function rowIdsForSelection(
  selection: SpreadsheetPresenceSelection | null,
  rowIds: string[] | null,
): string[] | null {
  if (!selection || !rowIds || rowIds.length === 0) return null;
  const seen = new Set<string>();
  const out: string[] = [];
  for (let r = selection.startRow; r <= selection.endRow; r++) {
    if (r <= 0) continue;
    const idx = r - 1;
    if (idx >= rowIds.length) continue;
    const id = rowIds[idx];
    if (!id || seen.has(id)) continue;
    seen.add(id);
    out.push(id);
  }
  return out.length > 0 ? out : null;
}
