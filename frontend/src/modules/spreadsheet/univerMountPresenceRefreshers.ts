import type { MutableRefObject } from "react";
import type * as Y from "yjs";
import {
  buildSpreadsheetRangeOverlays,
  buildSpreadsheetPresenceOverlays,
  normalizeSpreadsheetPresenceSelection,
  peersEditingSelection,
  type SpreadsheetAnchoredRange,
  type SpreadsheetPresenceOverlay,
  type SpreadsheetPresencePeer,
  type SpreadsheetPresenceSelection,
  type SpreadsheetRangeOverlay,
} from "./presenceOverlay";
import {
  buildSpreadsheetChartOverlays,
  type SpreadsheetChartOverlay,
} from "./spreadsheetChartOverlays";
import { readSpreadsheetCanvasFrame } from "./spreadsheetInteractionGuards";
import {
  readSpreadsheetScrollState,
  readSpreadsheetZoomRatio,
  subscribeSpreadsheetScroll,
  activateSpreadsheetSheet,
  scrollSpreadsheetWorksheetToCell,
} from "./spreadsheetUniverFacades";
import {
  spreadsheetCommentsForSelection,
  spreadsheetEditHistoryForSelection,
  type SpreadsheetCellComment,
  type SpreadsheetCellEditRecord,
} from "./yjsWorkbook";
import {
  sameComments,
  sameEditHistory,
  samePeerList,
} from "./spreadsheetCollaborationFormat";
import type { UniverMountWorkbookFacade } from "./univerMount-types";
import type { UniverWorksheetFacade } from "./yjsWorkbook-types";
import { defineText, sourceText } from "@/lib/i18n";

export interface UniverMountPresenceRefreshersParams {
  containerRef: MutableRefObject<HTMLDivElement | null>;
  workbook: UniverMountWorkbookFacade;
  snapshot: () => Record<string, unknown>;
  realtimeDocument: Y.Doc;
  peersRef: MutableRefObject<SpreadsheetPresencePeer[]>;
  localSelectionRef: MutableRefObject<SpreadsheetPresenceSelection | null>;
  citationFocusRef: MutableRefObject<SpreadsheetAnchoredRange | null>;
  setSelectedCellSelection: (selection: SpreadsheetPresenceSelection) => void;
  isCancelled: () => boolean;
  setPresenceOverlays: (overlays: SpreadsheetPresenceOverlay[]) => void;
  setChartOverlays: (overlays: SpreadsheetChartOverlay[]) => void;
  setCitationFocusOverlays: (overlays: SpreadsheetRangeOverlay[]) => void;
  setEditingConflictPeers: (
    updater: (current: SpreadsheetPresencePeer[]) => SpreadsheetPresencePeer[],
  ) => void;
  setSelectedEditHistory: (
    updater: (
      current: SpreadsheetCellEditRecord[],
    ) => SpreadsheetCellEditRecord[],
  ) => void;
  setSelectedComments: (
    updater: (current: SpreadsheetCellComment[]) => SpreadsheetCellComment[],
  ) => void;
}

export interface UniverMountPresenceRefreshers {
  focusCitation: (selection: SpreadsheetPresenceSelection) => void;
  readActiveSheet: () => UniverWorksheetFacade | null;
  refreshEditingConflict: (
    selection?: SpreadsheetPresenceSelection | null,
  ) => void;
  refreshSelectedEditHistory: (
    selection?: SpreadsheetPresenceSelection | null,
  ) => void;
  refreshSelectedComments: (
    selection?: SpreadsheetPresenceSelection | null,
  ) => void;
  refreshPresenceOverlays: () => void;
  schedulePresenceOverlayRefresh: () => void;
  bindActiveSheetScroll: () => void;
  disposeActiveSheetScroll: () => void;
  cancelScheduledPresenceRefresh: () => void;
}

/**
 * Groups the presence/overlay refresh closures that the Univer mount
 * effect wires up once the workbook facade is available. Extracted
 * verbatim from the mount effect; ``readCanvasFrame`` stays injectable
 * only via ``containerRef`` to match the original inline read.
 */
export function createUniverMountPresenceRefreshers(
  params: UniverMountPresenceRefreshersParams,
): UniverMountPresenceRefreshers {
  const {
    containerRef,
    workbook,
    snapshot,
    realtimeDocument,
    peersRef,
    localSelectionRef,
    citationFocusRef,
    setSelectedCellSelection,
    isCancelled,
    setPresenceOverlays,
    setChartOverlays,
    setCitationFocusOverlays,
    setEditingConflictPeers,
    setSelectedEditHistory,
    setSelectedComments,
  } = params;

  let activeSheetScrollDisposable: { dispose?: () => void } | null = null;
  let presenceRefreshFrame: number | null = null;

  const readActiveSheet = () => workbook.getActiveSheet?.() ?? null;

  const refreshEditingConflict = (selection = localSelectionRef.current) => {
    const nextPeers = peersEditingSelection(peersRef.current, selection);
    setEditingConflictPeers((current) =>
      samePeerList(current, nextPeers) ? current : nextPeers,
    );
  };

  const refreshSelectedEditHistory = (
    selection = localSelectionRef.current,
  ) => {
    const nextHistory = spreadsheetEditHistoryForSelection(
      realtimeDocument,
      selection,
    );
    setSelectedEditHistory((current) =>
      sameEditHistory(current, nextHistory) ? current : nextHistory,
    );
  };

  const refreshSelectedComments = (selection = localSelectionRef.current) => {
    const nextComments = spreadsheetCommentsForSelection(
      realtimeDocument,
      selection,
    );
    setSelectedComments((current) =>
      sameComments(current, nextComments) ? current : nextComments,
    );
  };

  const refreshPresenceOverlays = () => {
    const canvasFrame = readSpreadsheetCanvasFrame(containerRef.current);
    const activeSheet = readActiveSheet();
    const activeSheetId = activeSheet?.getSheetId?.() ?? null;
    const currentSnapshot = snapshot();
    const scrollState = readSpreadsheetScrollState(activeSheet);
    const zoomRatio = readSpreadsheetZoomRatio(activeSheet);
    setPresenceOverlays(
      buildSpreadsheetPresenceOverlays({
        peers: peersRef.current,
        activeSheetId,
        workbookSnapshot: currentSnapshot,
        canvasFrame,
        scrollState,
        zoomRatio,
      }),
    );
    setChartOverlays(
      buildSpreadsheetChartOverlays({
        workbookSnapshot: currentSnapshot,
        activeSheetId,
        canvasFrame,
        scrollState,
        zoomRatio,
      }),
    );
    setCitationFocusOverlays(
      buildSpreadsheetRangeOverlays({
        ranges: citationFocusRef.current ? [citationFocusRef.current] : [],
        activeSheetId,
        workbookSnapshot: currentSnapshot,
        canvasFrame,
        scrollState,
        zoomRatio,
      }),
    );
  };

  const schedulePresenceOverlayRefresh = () => {
    if (presenceRefreshFrame !== null) return;
    presenceRefreshFrame = window.requestAnimationFrame(() => {
      presenceRefreshFrame = null;
      if (!isCancelled()) refreshPresenceOverlays();
    });
  };

  const bindActiveSheetScroll = () => {
    activeSheetScrollDisposable?.dispose?.();
    activeSheetScrollDisposable = subscribeSpreadsheetScroll(
      readActiveSheet(),
      schedulePresenceOverlayRefresh,
    );
  };

  const disposeActiveSheetScroll = () => {
    activeSheetScrollDisposable?.dispose?.();
  };

  const focusCitation = (selection: SpreadsheetPresenceSelection) => {
    const target = normalizeSpreadsheetPresenceSelection(selection);
    if (!target) return;
    const worksheet = activateSpreadsheetSheet(workbook, target.sheetId);
    if (!worksheet) return;
    scrollSpreadsheetWorksheetToCell(
      worksheet,
      target.startRow,
      target.startColumn,
    );
    localSelectionRef.current = target;
    setSelectedCellSelection(target);
    citationFocusRef.current = {
      id: `citation-focus:${Date.now()}`,
      title: sourceText(defineText("Cited location")),
      ...target,
    };
    bindActiveSheetScroll();
    schedulePresenceOverlayRefresh();
  };

  const cancelScheduledPresenceRefresh = () => {
    if (presenceRefreshFrame !== null) {
      window.cancelAnimationFrame(presenceRefreshFrame);
      presenceRefreshFrame = null;
    }
  };

  return {
    focusCitation,
    readActiveSheet,
    refreshEditingConflict,
    refreshSelectedEditHistory,
    refreshSelectedComments,
    refreshPresenceOverlays,
    schedulePresenceOverlayRefresh,
    bindActiveSheetScroll,
    disposeActiveSheetScroll,
    cancelScheduledPresenceRefresh,
  };
}
