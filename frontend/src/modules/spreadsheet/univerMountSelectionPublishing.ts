import type { MutableRefObject } from "react";
import {
  eventHitsSpreadsheetCanvas,
  isEditableEventTarget,
  isReadOnlySpreadsheetEditKey,
} from "./spreadsheetInteractionGuards";
import {
  readSheetsSelectionsService,
  type SheetsSelectionsServiceFacade,
} from "./spreadsheetUniverFacades";
import {
  selectionForSpreadsheetPresencePublish,
  spreadsheetSelectionFromPresenceActivity,
  spreadsheetSelectionFromUniverSelection,
  spreadsheetSelectionFromUniverSelections,
  type SpreadsheetPresenceActivity,
  type SpreadsheetPresenceSelection,
} from "./presenceOverlay";
import { sameSpreadsheetSelection } from "./spreadsheetCollaborationFormat";
import type { UniverMountPresenceRefreshers } from "./univerMountPresenceRefreshers";

export interface UniverMountSelectionPublishingParams {
  facade: unknown;
  selectionsServiceToken: unknown;
  containerRef: MutableRefObject<HTMLDivElement | null>;
  readOnly: boolean;
  isCancelled: () => boolean;
  presence: Pick<
    UniverMountPresenceRefreshers,
    | "readActiveSheet"
    | "refreshEditingConflict"
    | "refreshSelectedEditHistory"
    | "refreshSelectedComments"
    | "schedulePresenceOverlayRefresh"
  >;
  publishSelectionRef: MutableRefObject<
    (selection: SpreadsheetPresenceSelection | null) => void
  >;
  publishActivityRef: MutableRefObject<
    (activity: SpreadsheetPresenceActivity | null) => void
  >;
  localSelectionRef: MutableRefObject<SpreadsheetPresenceSelection | null>;
  setSelectedCellSelection: (
    selection: SpreadsheetPresenceSelection | null,
  ) => void;
  setEditHistoryOpen: (open: boolean) => void;
  setCommentPanelOpen: (open: boolean) => void;
  setCommentDraft: (draft: string) => void;
}

export interface UniverMountSelectionPublishing {
  selectionService: SheetsSelectionsServiceFacade | null;
  publishLocalEditingActivity: (
    activity: SpreadsheetPresenceActivity | null,
  ) => void;
  publishCurrentSelection: (selections: unknown) => void;
  publishCurrentSelectionFromService: () => void;
  handleCellPointerDown: (event: PointerEvent) => void;
  handleCellKeyDown: (event: KeyboardEvent) => void;
  blockReadOnlyEdit: (event: Event) => void;
  publishSelectionAfterInput: () => void;
  selectionSubscription: { unsubscribe?: () => void } | undefined;
}

/**
 * Groups the selection/activity publishing closures the Univer mount
 * effect wires up once the workbook facade is available. Extracted
 * verbatim from the mount effect.
 */
export function createUniverMountSelectionPublishing(
  params: UniverMountSelectionPublishingParams,
): UniverMountSelectionPublishing {
  const {
    facade,
    selectionsServiceToken,
    containerRef,
    readOnly,
    isCancelled,
    presence,
    publishSelectionRef,
    publishActivityRef,
    localSelectionRef,
    setSelectedCellSelection,
    setEditHistoryOpen,
    setCommentPanelOpen,
    setCommentDraft,
  } = params;
  const {
    readActiveSheet,
    refreshEditingConflict,
    refreshSelectedEditHistory,
    refreshSelectedComments,
    schedulePresenceOverlayRefresh,
  } = presence;

  let hasUserInteractedWithCells = false;

  const selectionService = readSheetsSelectionsService(
    facade,
    selectionsServiceToken,
  );

  const publishLocalEditingActivity = (
    activity: SpreadsheetPresenceActivity | null,
  ) => {
    if (isCancelled()) return;
    publishActivityRef.current(activity);
    const activitySelection = spreadsheetSelectionFromPresenceActivity(activity);
    if (activitySelection) {
      hasUserInteractedWithCells = true;
      localSelectionRef.current = activitySelection;
      setSelectedCellSelection(activitySelection);
      publishSelectionRef.current(activitySelection);
      refreshSelectedEditHistory(activitySelection);
      refreshSelectedComments(activitySelection);
    }
    refreshEditingConflict();
    schedulePresenceOverlayRefresh();
  };

  const publishCurrentSelection = (selections: unknown) => {
    if (isCancelled()) return;
    const activeSheetId = readActiveSheet()?.getSheetId?.() ?? null;
    const previousSelection = localSelectionRef.current;
    const currentSelection =
      spreadsheetSelectionFromUniverSelection(
        selectionService?.getCurrentLastSelection?.(),
        activeSheetId,
      ) ??
      spreadsheetSelectionFromUniverSelections(selections, activeSheetId) ??
      spreadsheetSelectionFromUniverSelections(
        selectionService?.getCurrentSelections?.(),
        activeSheetId,
      );
    const retainedSelection =
      localSelectionRef.current?.sheetId === activeSheetId
        ? localSelectionRef.current
        : null;
    const stableSelection =
      currentSelection ?? (hasUserInteractedWithCells ? retainedSelection : null);
    const publishedSelection = selectionForSpreadsheetPresencePublish(
      stableSelection,
      hasUserInteractedWithCells,
    );
    localSelectionRef.current = publishedSelection;
    setSelectedCellSelection(publishedSelection);
    publishSelectionRef.current(publishedSelection);
    // Also publish the selected data row_ids to the
    // cross-workspace filter channel. Header row (Univer
    // index 0) is skipped; out-of-range rows that fall
    // beyond the materialized seed are silently dropped.
    refreshEditingConflict(publishedSelection);
    refreshSelectedEditHistory(publishedSelection);
    refreshSelectedComments(publishedSelection);
    if (!sameSpreadsheetSelection(previousSelection, publishedSelection)) {
      setEditHistoryOpen(false);
      setCommentPanelOpen(false);
      setCommentDraft("");
    }
    schedulePresenceOverlayRefresh();
  };

  const publishCurrentSelectionFromService = () =>
    publishCurrentSelection(selectionService?.getCurrentSelections?.());

  const handleCellPointerDown = (event: PointerEvent) => {
    if (readOnly) return;
    if (eventHitsSpreadsheetCanvas(event, containerRef.current)) {
      hasUserInteractedWithCells = true;
    }
  };

  const handleCellKeyDown = (event: KeyboardEvent) => {
    if (readOnly) {
      if (isReadOnlySpreadsheetEditKey(event)) event.preventDefault();
      return;
    }
    if (!isEditableEventTarget(event.target)) {
      hasUserInteractedWithCells = true;
    }
  };

  const blockReadOnlyEdit = (event: Event) => {
    if (readOnly) event.preventDefault();
  };

  const publishSelectionAfterInput = () => {
    if (readOnly) return;
    publishCurrentSelection(selectionService?.getCurrentSelections?.());
  };

  const selectionSubscription = selectionService?.selectionChanged$?.subscribe?.(
    (selections) => publishCurrentSelection(selections),
  );

  return {
    selectionService,
    publishLocalEditingActivity,
    publishCurrentSelection,
    publishCurrentSelectionFromService,
    handleCellPointerDown,
    handleCellKeyDown,
    blockReadOnlyEdit,
    publishSelectionAfterInput,
    selectionSubscription,
  };
}
