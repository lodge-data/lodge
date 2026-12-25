import {
  normalizeSpreadsheetPresenceActivity,
  normalizeSpreadsheetPresenceScrollState,
  type SpreadsheetPresenceActivity,
  type SpreadsheetPresenceScrollState,
} from "./presenceOverlay";
import { isPlainObject, positiveNumber } from "./spreadsheetPrimitiveUtils";

export interface SheetsSelectionsServiceFacade {
  selectionChanged$?: {
    subscribe?: (listener: (selections: unknown) => void) => {
      unsubscribe?: () => void;
    };
  };
  getCurrentSelections?: () => unknown;
  getCurrentLastSelection?: () => unknown;
}

export function readSheetsSelectionsService(
  facade: unknown,
  token: unknown,
): SheetsSelectionsServiceFacade | null {
  if (!isPlainObject(facade)) return null;
  const injector = facade._injector;
  if (!isPlainObject(injector) || typeof injector.get !== "function") {
    return null;
  }
  try {
    return injector.get(token) as SheetsSelectionsServiceFacade;
  } catch {
    return null;
  }
}

export interface SpreadsheetEditorBridgeFacade {
  currentEditCellState$?: {
    subscribe?: (listener: (state: unknown) => void) => {
      unsubscribe?: () => void;
    };
  };
  visible$?: {
    subscribe?: (listener: (state: unknown) => void) => {
      unsubscribe?: () => void;
    };
  };
  getEditCellState?: () => unknown;
  getEditLocation?: () => unknown;
  isVisible?: () => unknown;
}

export function readEditorBridgeService(
  facade: unknown,
  token: unknown,
): SpreadsheetEditorBridgeFacade | null {
  if (!isPlainObject(facade) || !token) return null;
  const injector = facade._injector;
  if (!isPlainObject(injector) || typeof injector.get !== "function") {
    return null;
  }
  try {
    return injector.get(token) as SpreadsheetEditorBridgeFacade;
  } catch {
    return null;
  }
}

export function readSpreadsheetEditorVisible(
  editorBridge: SpreadsheetEditorBridgeFacade | null,
): boolean {
  if (!editorBridge || typeof editorBridge.isVisible !== "function") {
    return false;
  }
  try {
    const visible = editorBridge.isVisible();
    return isPlainObject(visible) && visible.visible === true;
  } catch {
    return false;
  }
}

export function spreadsheetPresenceActivityFromEditorState(
  state: unknown,
): SpreadsheetPresenceActivity | null {
  if (!isPlainObject(state)) return null;
  return normalizeSpreadsheetPresenceActivity({
    kind: "editing",
    sheetId: state.sheetId,
    row: state.row,
    column: state.column,
  });
}

export function spreadsheetPresenceActivityFromEditParams(
  params: unknown,
): SpreadsheetPresenceActivity | null {
  if (!isPlainObject(params)) return null;
  const sheetId =
    readWorksheetSheetId(params.worksheet) ??
    (typeof params.sheetId === "string" ? params.sheetId : null);
  return normalizeSpreadsheetPresenceActivity({
    kind: "editing",
    sheetId,
    row: params.row,
    column: params.column,
  });
}

interface SpreadsheetWorkbookFacade {
  getActiveSheet?: () => unknown;
  getSheetBySheetId?: (sheetId: string) => unknown;
  setActiveSheet?: (sheet: unknown) => unknown;
}

interface SpreadsheetWorksheetFacade {
  getSheetId?: () => string;
  scrollToCell?: (row: number, column: number, duration?: number) => unknown;
}

export function activateSpreadsheetSheet(
  workbook: unknown,
  sheetId: string,
): SpreadsheetWorksheetFacade | null {
  if (!isPlainObject(workbook)) return null;
  const workbookFacade = workbook as SpreadsheetWorkbookFacade;
  let worksheet = safeGetActiveSheet(workbookFacade);
  if (readWorksheetSheetId(worksheet) === sheetId) {
    return worksheet as SpreadsheetWorksheetFacade;
  }
  worksheet = safeGetSheetById(workbookFacade, sheetId);
  if (!worksheet) return null;
  try {
    const activated = workbookFacade.setActiveSheet?.(worksheet);
    return (safeGetActiveSheet(workbookFacade) ??
      (isPlainObject(activated)
        ? activated
        : worksheet)) as SpreadsheetWorksheetFacade;
  } catch {
    try {
      const activated = workbookFacade.setActiveSheet?.(sheetId);
      return (safeGetActiveSheet(workbookFacade) ??
        (isPlainObject(activated)
          ? activated
          : worksheet)) as SpreadsheetWorksheetFacade;
    } catch {
      return worksheet as SpreadsheetWorksheetFacade;
    }
  }
}

export function scrollSpreadsheetWorksheetToCell(
  worksheet: unknown,
  row: number,
  column: number,
): void {
  if (
    !isPlainObject(worksheet) ||
    typeof worksheet.scrollToCell !== "function"
  ) {
    return;
  }
  try {
    (worksheet as SpreadsheetWorksheetFacade).scrollToCell?.(row, column, 0);
  } catch {
    // Univer scroll is best-effort for sheets that are being switched in.
  }
}

function safeGetActiveSheet(
  workbook: SpreadsheetWorkbookFacade,
): unknown | null {
  try {
    return workbook.getActiveSheet?.() ?? null;
  } catch {
    return null;
  }
}

function safeGetSheetById(
  workbook: SpreadsheetWorkbookFacade,
  sheetId: string,
): unknown | null {
  try {
    return workbook.getSheetBySheetId?.(sheetId) ?? null;
  } catch {
    return null;
  }
}

function readWorksheetSheetId(worksheet: unknown): string | null {
  if (!isPlainObject(worksheet) || typeof worksheet.getSheetId !== "function") {
    return null;
  }
  try {
    const sheetId = (worksheet as SpreadsheetWorksheetFacade).getSheetId?.();
    return typeof sheetId === "string" ? sheetId : null;
  } catch {
    return null;
  }
}

interface SpreadsheetWorksheetScrollFacade {
  getScrollState?: () => unknown;
  onScroll?: (listener: (scrollState: unknown) => void) => {
    dispose?: () => void;
  };
}

interface SpreadsheetWorksheetZoomFacade {
  getZoomRatio?: () => unknown;
  getConfig?: () => unknown;
}

export function readSpreadsheetScrollState(
  worksheet: unknown,
): SpreadsheetPresenceScrollState | null {
  if (
    !isPlainObject(worksheet) ||
    typeof worksheet.getScrollState !== "function"
  ) {
    return null;
  }
  try {
    return normalizeSpreadsheetPresenceScrollState(worksheet.getScrollState());
  } catch {
    return null;
  }
}

export function readSpreadsheetZoomRatio(worksheet: unknown): number | null {
  if (!isPlainObject(worksheet)) return null;
  const zoomFacade = worksheet as SpreadsheetWorksheetZoomFacade;
  try {
    const zoomRatio = positiveNumber(zoomFacade.getZoomRatio?.());
    if (zoomRatio !== null) return zoomRatio;
  } catch {
    // Fall through to the worksheet config shape exposed by Univer.
  }
  try {
    const config = zoomFacade.getConfig?.();
    return isPlainObject(config) ? positiveNumber(config.zoomRatio) : null;
  } catch {
    return null;
  }
}

export function subscribeSpreadsheetScroll(
  worksheet: unknown,
  listener: () => void,
): { dispose?: () => void } | null {
  if (!isPlainObject(worksheet) || typeof worksheet.onScroll !== "function") {
    return null;
  }
  try {
    return (
      (worksheet as SpreadsheetWorksheetScrollFacade).onScroll?.(() =>
        listener(),
      ) ?? null
    );
  } catch {
    return null;
  }
}
