import { defineSourceText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import { cellRef } from "./a1Notation";

export interface SpreadsheetPresenceSelection {
  sheetId: string;
  startRow: number;
  startColumn: number;
  endRow: number;
  endColumn: number;
}

export interface SpreadsheetPresenceActivity {
  kind: "editing";
  sheetId: string;
  row: number;
  column: number;
}

export interface SpreadsheetPresencePeer {
  clientId: number;
  userId: string;
  name: string;
  color: string;
  selection: SpreadsheetPresenceSelection | null;
  activity: SpreadsheetPresenceActivity | null;
}

export interface SpreadsheetPresenceCanvasFrame {
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface SpreadsheetPresenceScrollState {
  offsetX: number;
  offsetY: number;
  sheetViewStartColumn: number;
  sheetViewStartRow: number;
}

export interface SpreadsheetPresenceOverlay {
  clientId: number;
  userId: string;
  name: string;
  color: string;
  label: LocalizedText;
  activity: SpreadsheetPresenceActivity | null;
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface SpreadsheetAnchoredRange {
  id: string;
  sheetId: string;
  startRow: number;
  startColumn: number;
  endRow: number;
  endColumn: number;
  title?: string;
}

export interface SpreadsheetRangeOverlay {
  id: string;
  title?: string;
  left: number;
  top: number;
  width: number;
  height: number;
}

interface BuildSpreadsheetPresenceOverlaysParams {
  peers: SpreadsheetPresencePeer[];
  activeSheetId: string | null;
  workbookSnapshot: Record<string, unknown>;
  canvasFrame: SpreadsheetPresenceCanvasFrame | null;
  scrollState?: SpreadsheetPresenceScrollState | null;
  zoomRatio?: number | null;
}

interface BuildSpreadsheetRangeOverlaysParams {
  ranges: SpreadsheetAnchoredRange[];
  activeSheetId: string | null;
  workbookSnapshot: Record<string, unknown>;
  canvasFrame: SpreadsheetPresenceCanvasFrame | null;
  scrollState?: SpreadsheetPresenceScrollState | null;
  zoomRatio?: number | null;
}

const DEFAULT_ROW_HEADER_WIDTH = 46;
const DEFAULT_COLUMN_HEADER_HEIGHT = 20;
const DEFAULT_COLUMN_WIDTH = 88;
const DEFAULT_ROW_HEIGHT = 24;

export function normalizeSpreadsheetPresenceSelection(
  value: unknown,
): SpreadsheetPresenceSelection | null {
  if (!isPlainObject(value)) return null;
  const sheetId = typeof value.sheetId === "string" ? value.sheetId : null;
  const startRow = numericIndex(value.startRow);
  const startColumn = numericIndex(value.startColumn);
  const endRow = numericIndex(value.endRow);
  const endColumn = numericIndex(value.endColumn);
  if (
    !sheetId ||
    startRow === null ||
    startColumn === null ||
    endRow === null ||
    endColumn === null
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

export function normalizeSpreadsheetPresenceScrollState(
  value: unknown,
): SpreadsheetPresenceScrollState | null {
  if (!isPlainObject(value)) return null;
  const offsetX = nonNegativeNumber(value.offsetX);
  const offsetY = nonNegativeNumber(value.offsetY);
  const sheetViewStartColumn = numericIndex(value.sheetViewStartColumn);
  const sheetViewStartRow = numericIndex(value.sheetViewStartRow);
  if (
    offsetX === null ||
    offsetY === null ||
    sheetViewStartColumn === null ||
    sheetViewStartRow === null
  ) {
    return null;
  }
  return { offsetX, offsetY, sheetViewStartColumn, sheetViewStartRow };
}

export function normalizeSpreadsheetPresenceActivity(
  value: unknown,
): SpreadsheetPresenceActivity | null {
  if (!isPlainObject(value)) return null;
  const kind = value.kind === "editing" ? value.kind : null;
  const sheetId = typeof value.sheetId === "string" ? value.sheetId : null;
  const row = numericIndex(value.row);
  const column = numericIndex(value.column);
  if (!kind || !sheetId || row === null || column === null) return null;
  return { kind, sheetId, row, column };
}

export function spreadsheetSelectionFromUniverSelections(
  selections: unknown,
  sheetId: string | null,
): SpreadsheetPresenceSelection | null {
  if (!sheetId || !Array.isArray(selections) || selections.length === 0) {
    return null;
  }
  for (let index = selections.length - 1; index >= 0; index--) {
    const selection = selections[index];
    if (!isPlainObject(selection) || !isPlainObject(selection.primary))
      continue;
    const normalized = spreadsheetSelectionFromUniverSelection(
      selection,
      sheetId,
    );
    if (normalized) return normalized;
  }
  for (let index = selections.length - 1; index >= 0; index--) {
    const selection = selections[index];
    const normalized = spreadsheetSelectionFromUniverSelection(
      selection,
      sheetId,
    );
    if (normalized) return normalized;
  }
  return null;
}

export function spreadsheetSelectionFromUniverSelection(
  selection: unknown,
  sheetId: string | null,
): SpreadsheetPresenceSelection | null {
  if (!sheetId || !isPlainObject(selection)) return null;
  const range = isPlainObject(selection.range) ? selection.range : selection;
  const normalizedRange = normalizeSpreadsheetPresenceSelection({
    ...range,
    sheetId,
  });
  if (normalizedRange) return normalizedRange;

  const primary = selection.primary;
  if (!isPlainObject(primary)) return null;
  const row = numericIndex(primary.actualRow) ?? numericIndex(primary.startRow);
  const column =
    numericIndex(primary.actualColumn) ?? numericIndex(primary.startColumn);
  if (row === null || column === null) return null;
  return {
    sheetId,
    startRow: row,
    startColumn: column,
    endRow: row,
    endColumn: column,
  };
}

export function selectionForSpreadsheetPresencePublish(
  selection: SpreadsheetPresenceSelection | null,
  hasUserInteracted: boolean,
): SpreadsheetPresenceSelection | null {
  return hasUserInteracted ? selection : null;
}

export function spreadsheetSelectionFromPresenceActivity(
  activity: SpreadsheetPresenceActivity | null,
): SpreadsheetPresenceSelection | null {
  if (!activity) return null;
  return {
    sheetId: activity.sheetId,
    startRow: activity.row,
    startColumn: activity.column,
    endRow: activity.row,
    endColumn: activity.column,
  };
}

export function selectionForSpreadsheetPresencePeer(
  peer: Pick<SpreadsheetPresencePeer, "activity" | "selection">,
): SpreadsheetPresenceSelection | null {
  return (
    spreadsheetSelectionFromPresenceActivity(peer.activity) ?? peer.selection
  );
}

export function peersEditingSelection(
  peers: SpreadsheetPresencePeer[],
  selection: SpreadsheetPresenceSelection | null,
): SpreadsheetPresencePeer[] {
  if (!selection) return [];
  return peers.filter((peer) => {
    const editingSelection = spreadsheetSelectionFromPresenceActivity(
      peer.activity,
    );
    return editingSelection
      ? spreadsheetSelectionsIntersect(selection, editingSelection)
      : false;
  });
}

export function buildSpreadsheetPresenceOverlays({
  peers,
  activeSheetId,
  workbookSnapshot,
  canvasFrame,
  scrollState,
  zoomRatio,
}: BuildSpreadsheetPresenceOverlaysParams): SpreadsheetPresenceOverlay[] {
  if (!activeSheetId || !canvasFrame) return [];
  const sheet = sheetSnapshot(workbookSnapshot, activeSheetId);
  if (!sheet) return [];
  const metrics = sheetMetrics(sheet, scrollState, zoomRatio);
  const gridBounds = {
    left: canvasFrame.left + metrics.rowHeaderWidth,
    top: canvasFrame.top + metrics.columnHeaderHeight,
    width: Math.max(0, canvasFrame.width - metrics.rowHeaderWidth),
    height: Math.max(0, canvasFrame.height - metrics.columnHeaderHeight),
  };
  if (gridBounds.width <= 0 || gridBounds.height <= 0) return [];

  const overlays: SpreadsheetPresenceOverlay[] = [];
  for (const peer of peers) {
    const activity: SpreadsheetPresenceActivity | null =
      peer.activity?.kind === "editing" &&
      peer.activity.sheetId === activeSheetId
        ? peer.activity
        : null;
    const selection: SpreadsheetPresenceSelection | null = activity
      ? spreadsheetSelectionFromPresenceActivity(activity)
      : peer.selection;
    if (!selection || selection.sheetId !== activeSheetId) continue;
    const rect = selectionRect(selection, canvasFrame, metrics);
    const clipped = intersectRects(rect, gridBounds);
    if (!clipped) continue;
    overlays.push({
      clientId: peer.clientId,
      userId: peer.userId,
      name: peer.name,
      color: peer.color,
      label: activity
        ? defineSourceText("{value0} editing {value1}", {
            value0: peer.name,
            value1: formatSpreadsheetSelection(selection),
          })
        : defineSourceText("{value0} {value1}", {
            value0: peer.name,
            value1: formatSpreadsheetSelection(selection),
          }),
      activity,
      ...clipped,
    });
  }
  return overlays;
}

export function buildSpreadsheetRangeOverlays({
  ranges,
  activeSheetId,
  workbookSnapshot,
  canvasFrame,
  scrollState,
  zoomRatio,
}: BuildSpreadsheetRangeOverlaysParams): SpreadsheetRangeOverlay[] {
  if (!activeSheetId || !canvasFrame || ranges.length === 0) return [];
  const sheet = sheetSnapshot(workbookSnapshot, activeSheetId);
  if (!sheet) return [];
  const metrics = sheetMetrics(sheet, scrollState, zoomRatio);
  const gridBounds = {
    left: canvasFrame.left + metrics.rowHeaderWidth,
    top: canvasFrame.top + metrics.columnHeaderHeight,
    width: Math.max(0, canvasFrame.width - metrics.rowHeaderWidth),
    height: Math.max(0, canvasFrame.height - metrics.columnHeaderHeight),
  };
  if (gridBounds.width <= 0 || gridBounds.height <= 0) return [];
  return ranges.flatMap((range) => {
    if (range.sheetId !== activeSheetId) return [];
    const rect = selectionRect(range, canvasFrame, metrics);
    const clipped = intersectRects(rect, gridBounds);
    if (!clipped) return [];
    return [{ id: range.id, title: range.title, ...clipped }];
  });
}

export function formatSpreadsheetSelection(
  selection: SpreadsheetPresenceSelection,
): string {
  const start = cellRef(selection.startRow, selection.startColumn);
  const end = cellRef(selection.endRow, selection.endColumn);
  return start === end ? start : `${start}:${end}`;
}

export function formatSpreadsheetPresenceActivity(
  activity: SpreadsheetPresenceActivity,
): string {
  return formatSpreadsheetSelection({
    sheetId: activity.sheetId,
    startRow: activity.row,
    startColumn: activity.column,
    endRow: activity.row,
    endColumn: activity.column,
  });
}

interface SheetMetrics {
  zoomRatio: number;
  rowHeaderWidth: number;
  columnHeaderHeight: number;
  defaultColumnWidth: number;
  defaultRowHeight: number;
  viewportStartColumn: number;
  viewportStartRow: number;
  viewportOffsetX: number;
  viewportOffsetY: number;
  rowData: Record<string, unknown>;
  columnData: Record<string, unknown>;
}

function selectionRect(
  selection: SpreadsheetPresenceSelection,
  canvasFrame: SpreadsheetPresenceCanvasFrame,
  metrics: SheetMetrics,
): SpreadsheetPresenceCanvasFrame {
  const left =
    canvasFrame.left +
    metrics.rowHeaderWidth -
    metrics.viewportOffsetX +
    offsetFromViewportStart(
      metrics.columnData,
      metrics.defaultColumnWidth,
      metrics.viewportStartColumn,
      selection.startColumn,
      "w",
      metrics.zoomRatio,
    );
  const top =
    canvasFrame.top +
    metrics.columnHeaderHeight -
    metrics.viewportOffsetY +
    offsetFromViewportStart(
      metrics.rowData,
      metrics.defaultRowHeight,
      metrics.viewportStartRow,
      selection.startRow,
      "h",
      metrics.zoomRatio,
    );
  const width = spanForAxis(
    metrics.columnData,
    metrics.defaultColumnWidth,
    selection.startColumn,
    selection.endColumn,
    "w",
    metrics.zoomRatio,
  );
  const height = spanForAxis(
    metrics.rowData,
    metrics.defaultRowHeight,
    selection.startRow,
    selection.endRow,
    "h",
    metrics.zoomRatio,
  );
  return { left, top, width, height };
}

function sheetMetrics(
  sheet: Record<string, unknown>,
  scrollState: SpreadsheetPresenceScrollState | null | undefined,
  liveZoomRatio: number | null | undefined,
): SheetMetrics {
  const rowHeader = isPlainObject(sheet.rowHeader) ? sheet.rowHeader : {};
  const columnHeader = isPlainObject(sheet.columnHeader)
    ? sheet.columnHeader
    : {};
  const zoomRatio =
    positiveNumber(liveZoomRatio) ??
    positiveNumber(sheet.zoomRatio) ??
    positiveNumber(sheetZoomRatioFromConfig(sheet)) ??
    1;
  const baseRowHeaderWidth =
    positiveNumber(rowHeader.width) ?? DEFAULT_ROW_HEADER_WIDTH;
  const baseColumnHeaderHeight =
    positiveNumber(columnHeader.height) ?? DEFAULT_COLUMN_HEADER_HEIGHT;
  const baseDefaultColumnWidth =
    positiveNumber(sheet.defaultColumnWidth) ?? DEFAULT_COLUMN_WIDTH;
  const baseDefaultRowHeight =
    positiveNumber(sheet.defaultRowHeight) ?? DEFAULT_ROW_HEIGHT;
  const viewportOffsetX =
    scrollState?.offsetX ?? nonNegativeNumber(sheet.scrollLeft) ?? 0;
  const viewportOffsetY =
    scrollState?.offsetY ?? nonNegativeNumber(sheet.scrollTop) ?? 0;
  return {
    zoomRatio,
    rowHeaderWidth: baseRowHeaderWidth * zoomRatio,
    columnHeaderHeight: baseColumnHeaderHeight * zoomRatio,
    defaultColumnWidth: baseDefaultColumnWidth,
    defaultRowHeight: baseDefaultRowHeight,
    viewportStartColumn: scrollState?.sheetViewStartColumn ?? 0,
    viewportStartRow: scrollState?.sheetViewStartRow ?? 0,
    viewportOffsetX: viewportOffsetX * zoomRatio,
    viewportOffsetY: viewportOffsetY * zoomRatio,
    rowData: isPlainObject(sheet.rowData) ? sheet.rowData : {},
    columnData: isPlainObject(sheet.columnData) ? sheet.columnData : {},
  };
}

function sheetZoomRatioFromConfig(sheet: Record<string, unknown>): unknown {
  return isPlainObject(sheet.config) ? sheet.config.zoomRatio : null;
}

function offsetFromViewportStart(
  data: Record<string, unknown>,
  fallbackSize: number,
  viewportStartIndex: number,
  targetIndex: number,
  sizeKey: "h" | "w",
  zoomRatio: number,
): number {
  let offset = 0;
  if (targetIndex >= viewportStartIndex) {
    for (let index = viewportStartIndex; index < targetIndex; index++) {
      offset += axisSize(data[String(index)], fallbackSize, sizeKey, zoomRatio);
    }
  } else {
    for (let index = targetIndex; index < viewportStartIndex; index++) {
      offset -= axisSize(data[String(index)], fallbackSize, sizeKey, zoomRatio);
    }
  }
  return offset;
}

function spanForAxis(
  data: Record<string, unknown>,
  fallbackSize: number,
  startIndex: number,
  endIndex: number,
  sizeKey: "h" | "w",
  zoomRatio: number,
): number {
  let size = 0;
  for (let index = startIndex; index <= endIndex; index++) {
    size += axisSize(data[String(index)], fallbackSize, sizeKey, zoomRatio);
  }
  return Math.max(1, size);
}

function axisSize(
  value: unknown,
  fallbackSize: number,
  sizeKey: "h" | "w",
  zoomRatio: number,
): number {
  if (!isPlainObject(value)) return fallbackSize * zoomRatio;
  if (value.hd === 1 || value.hidden === true) return 0;
  return (positiveNumber(value[sizeKey]) ?? fallbackSize) * zoomRatio;
}

function sheetSnapshot(
  workbookSnapshot: Record<string, unknown>,
  sheetId: string,
): Record<string, unknown> | null {
  const sheets = isPlainObject(workbookSnapshot.sheets)
    ? workbookSnapshot.sheets
    : {};
  const sheet = sheets[sheetId];
  return isPlainObject(sheet) ? sheet : null;
}

function intersectRects(
  rect: SpreadsheetPresenceCanvasFrame,
  bounds: SpreadsheetPresenceCanvasFrame,
): SpreadsheetPresenceCanvasFrame | null {
  const left = Math.max(rect.left, bounds.left);
  const top = Math.max(rect.top, bounds.top);
  const right = Math.min(rect.left + rect.width, bounds.left + bounds.width);
  const bottom = Math.min(rect.top + rect.height, bounds.top + bounds.height);
  if (right <= left || bottom <= top) return null;
  return {
    left,
    top,
    width: right - left,
    height: bottom - top,
  };
}

function spreadsheetSelectionsIntersect(
  left: SpreadsheetPresenceSelection,
  right: SpreadsheetPresenceSelection,
): boolean {
  return (
    left.sheetId === right.sheetId &&
    left.startRow <= right.endRow &&
    left.endRow >= right.startRow &&
    left.startColumn <= right.endColumn &&
    left.endColumn >= right.startColumn
  );
}

function numericIndex(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 0
    ? value
    : null;
}

function positiveNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value > 0
    ? value
    : null;
}

function nonNegativeNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : null;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
