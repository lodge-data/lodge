import {
  buildSpreadsheetRangeOverlays,
  type SpreadsheetPresenceCanvasFrame,
  type SpreadsheetPresenceScrollState,
  type SpreadsheetRangeOverlay,
} from "./presenceOverlay";
import { isPlainObject, numericIndex } from "./spreadsheetPrimitiveUtils";

export interface SpreadsheetChartOverlay extends SpreadsheetRangeOverlay {
  spec: Record<string, unknown>;
}

export function buildSpreadsheetChartOverlays({
  workbookSnapshot,
  activeSheetId,
  canvasFrame,
  scrollState,
  zoomRatio,
}: {
  workbookSnapshot: Record<string, unknown>;
  activeSheetId: string | null;
  canvasFrame: SpreadsheetPresenceCanvasFrame | null;
  scrollState: SpreadsheetPresenceScrollState | null;
  zoomRatio: number | null;
}): SpreadsheetChartOverlay[] {
  const charts = spreadsheetChartsFromSnapshot(workbookSnapshot);
  const geometry = buildSpreadsheetRangeOverlays({
    ranges: charts.map((chart) => ({
      id: chart.id,
      sheetId: chart.sheetId,
      title: chart.title,
      ...chart.anchorRange,
    })),
    activeSheetId,
    workbookSnapshot,
    canvasFrame,
    scrollState,
    zoomRatio,
  });
  const chartsById = new Map(charts.map((chart) => [chart.id, chart]));
  return geometry.flatMap((overlay) => {
    const chart = chartsById.get(overlay.id);
    if (!chart) return [];
    return [{ ...overlay, spec: chart.spec }];
  });
}

function spreadsheetChartsFromSnapshot(snapshot: Record<string, unknown>): {
  id: string;
  sheetId: string;
  title?: string;
  anchorRange: {
    startRow: number;
    startColumn: number;
    endRow: number;
    endColumn: number;
  };
  spec: Record<string, unknown>;
}[] {
  const custom = isPlainObject(snapshot.custom) ? snapshot.custom : {};
  const lodge = isPlainObject(custom.lodge) ? custom.lodge : {};
  const charts = Array.isArray(lodge.charts) ? lodge.charts : [];
  return charts.flatMap((chart) => {
    if (!isPlainObject(chart) || !isPlainObject(chart.spec)) return [];
    const id = typeof chart.id === "string" ? chart.id : null;
    const sheetId = typeof chart.sheet_id === "string" ? chart.sheet_id : null;
    const anchorRange = normalizeChartRange(chart.anchor_range);
    if (!id || !sheetId || !anchorRange) return [];
    return [
      {
        id,
        sheetId,
        title: typeof chart.title === "string" ? chart.title : undefined,
        anchorRange,
        spec: chart.spec,
      },
    ];
  });
}

function normalizeChartRange(value: unknown): {
  startRow: number;
  startColumn: number;
  endRow: number;
  endColumn: number;
} | null {
  if (!isPlainObject(value)) return null;
  const startRow = numericIndex(value.startRow);
  const startColumn = numericIndex(value.startColumn);
  const endRow = numericIndex(value.endRow);
  const endColumn = numericIndex(value.endColumn);
  if (
    startRow === null ||
    startColumn === null ||
    endRow === null ||
    endColumn === null
  ) {
    return null;
  }
  return {
    startRow: Math.min(startRow, endRow),
    startColumn: Math.min(startColumn, endColumn),
    endRow: Math.max(startRow, endRow),
    endColumn: Math.max(startColumn, endColumn),
  };
}
