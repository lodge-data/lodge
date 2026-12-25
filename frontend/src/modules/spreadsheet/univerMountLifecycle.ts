import {
  SPREADSHEET_LOCAL_ORIGIN,
  applyYDocWorkbookToUniver,
  observeSpreadsheetCellComments,
  observeSpreadsheetEditHistory,
  rangesFromSetRangeValuesCommand,
  rangesFromSheetEditParams,
  syncWorkbookSnapshotToYDoc,
  yDocHasWorkbookState,
} from "./yjsWorkbook";
import {
  isSpreadsheetGeometryCommand,
  isStructuralSheetCommand,
} from "./spreadsheetInteractionGuards";
import { spreadsheetPresenceActivityFromEditParams } from "./spreadsheetUniverFacades";
import { bootstrapUniverMountWorkbook } from "./univerMountBootstrap";
import { createUniverMountPresenceRefreshers } from "./univerMountPresenceRefreshers";
import { createUniverMountSelectionPublishing } from "./univerMountSelectionPublishing";
import { createUniverMountRangeSync } from "./univerMountRangeSync";
import { createUniverMountEditorBridge } from "./univerMountEditorBridge";
import type { UniverMountLifecycleParams } from "./univerMount-types";
export type { UniverMountLifecycleParams } from "./univerMount-types";


/** Mount the workbook, bind realtime and presence listeners, and dispose them together. */
export function mountUniverWorkbook(
  params: UniverMountLifecycleParams,
): () => void {
  const {
    containerRef,
    workspaceId,
    realtimeDocument,
    readOnly,
    locale,
    seedRef,
    jumpToSelectionRef,
    snapshotRef,
    suppressAutosaveRef,
    onSavedRef,
    peersRef,
    publishSelectionRef,
    publishActivityRef,
    localUserRef,
    localSelectionRef,
    citationFocusRef,
    refreshPresenceOverlayRef,
    refreshEditingConflictRef,
    refreshEditHistoryRef,
    refreshCommentsRef,
    setBootError,
    setBooting,
    setPresenceOverlays,
    setChartOverlays,
    setCitationFocusOverlays,
    setEditingConflictPeers,
    setSelectedEditHistory,
    setEditHistoryOpen,
    setSelectedComments,
    setCommentPanelOpen,
    setCommentDraft,
    setSelectedCellSelection,
  } = params;

  let cancelled = false;
  let univer: { dispose: () => void } | null = null;
  let remoteApplyTimer: number | null = null;
  const applyingRemoteRef = { current: false };
  const cleanupRef: { current: (() => void) | null } = { current: null };
  // These fire from the outer effect cleanup (which can run before the
  // async boot below finishes), so they're populated once the presence
  // refresher and range-sync helpers exist, mirroring ``cleanupRef``.
  const cancelPresenceRefreshRef: { current: (() => void) | null } = {
    current: null,
  };
  const clearFullSnapshotSyncTimerRef: { current: (() => void) | null } = {
    current: null,
  };
  setBooting(true);
  setBootError(null);

  (async () => {
    try {
      const boot = await bootstrapUniverMountWorkbook({
        containerRef,
        workspaceId,
        realtimeDocument,
        readOnly,
        locale,
        seedRef,
        isCancelled: () => cancelled,
        setBootError,
        setBooting,
      });
      if (!boot) return;
      const {
        facade,
        workbook,
        selectionsServiceToken,
        editorBridgeServiceToken,
      } = boot;
      univer = { dispose: boot.univerDispose };

      const snapshot = () =>
        workbook.save() as unknown as Record<string, unknown>;
      if (snapshotRef) snapshotRef.current = snapshot;

      const presence = createUniverMountPresenceRefreshers({
        containerRef,
        workbook,
        snapshot,
        realtimeDocument,
        peersRef,
        localSelectionRef,
        citationFocusRef,
        setSelectedCellSelection,
        isCancelled: () => cancelled,
        setPresenceOverlays,
        setChartOverlays,
        setCitationFocusOverlays,
        setEditingConflictPeers,
        setSelectedEditHistory,
        setSelectedComments,
      });
      refreshPresenceOverlayRef.current = presence.refreshPresenceOverlays;
      refreshEditingConflictRef.current = () =>
        presence.refreshEditingConflict();
      refreshEditHistoryRef.current = () =>
        presence.refreshSelectedEditHistory();
      refreshCommentsRef.current = () => presence.refreshSelectedComments();
      cancelPresenceRefreshRef.current =
        presence.cancelScheduledPresenceRefresh;

      if (jumpToSelectionRef) {
        jumpToSelectionRef.current = presence.focusCitation;
      }

      const selection = createUniverMountSelectionPublishing({
        facade,
        selectionsServiceToken,
        containerRef,
        readOnly,
        isCancelled: () => cancelled,
        presence,
        publishSelectionRef,
        publishActivityRef,
        localSelectionRef,
        setSelectedCellSelection,
        setEditHistoryOpen,
        setCommentPanelOpen,
        setCommentDraft,
      });

      if (!yDocHasWorkbookState(realtimeDocument)) {
        syncWorkbookSnapshotToYDoc(realtimeDocument, snapshot(), {
          replaceCells: true,
          origin: SPREADSHEET_LOCAL_ORIGIN,
        });
      }

      const rangeSync = createUniverMountRangeSync({
        realtimeDocument,
        snapshot,
        isCancelled: () => cancelled,
        applyingRemoteRef,
        suppressAutosaveRef,
        localUserRef,
        onSavedRef,
        refreshSelectedEditHistory: () => presence.refreshSelectedEditHistory(),
      });
      clearFullSnapshotSyncTimerRef.current =
        rangeSync.clearFullSnapshotSyncTimer;

      const editorBridge = createUniverMountEditorBridge({
        facade,
        editorBridgeServiceToken,
        publishLocalEditingActivity: selection.publishLocalEditingActivity,
      });

      const editStartedDisposable = facade.addEvent(
        facade.Event.SheetEditStarted,
        (editParams) => {
          const activity =
            spreadsheetPresenceActivityFromEditParams(editParams);
          if (activity) selection.publishLocalEditingActivity(activity);
        },
      );
      const editEvent = facade.Event.SheetEditEnded;
      const editDisposable = facade.addEvent(editEvent, (editParams) => {
        selection.publishLocalEditingActivity(null);
        // Only persist confirmed edits — abandoned escapes etc.
        // emit ``isConfirm: false`` and shouldn't churn realtime.
        if (
          typeof editParams === "object" &&
          editParams !== null &&
          "isConfirm" in editParams &&
          (editParams as { isConfirm?: boolean }).isConfirm === false
        ) {
          return;
        }
        rangeSync.publishRanges(rangesFromSheetEditParams(editParams));
      });
      const activeSheetDisposable = facade.addEvent(
        facade.Event.ActiveSheetChanged,
        () => {
          presence.bindActiveSheetScroll();
          selection.publishCurrentSelectionFromService();
          editorBridge.publishEditorBridgeActivity();
        },
      );
      presence.bindActiveSheetScroll();
      publishSelectionRef.current(null);
      publishActivityRef.current(null);
      const commandDisposable = facade.addEvent(
        facade.Event.CommandExecuted,
        (event) => {
          if (isSpreadsheetGeometryCommand(event?.id)) {
            presence.schedulePresenceOverlayRefresh();
          }
          if (
            cancelled ||
            applyingRemoteRef.current ||
            suppressAutosaveRef?.current ||
            event?.options?.fromSpreadsheetRealtime
          ) {
            return;
          }
          if (event?.id === "sheet.command.set-range-values") {
            const ranges = rangesFromSetRangeValuesCommand(event.params);
            if (ranges.length > 0) {
              rangeSync.publishRanges(ranges);
            } else {
              rangeSync.scheduleFullSnapshotSync();
            }
            return;
          }
          if (isStructuralSheetCommand(event?.id)) {
            rangeSync.scheduleFullSnapshotSync();
          }
        },
      );
      const applyRemote = () => {
        if (remoteApplyTimer !== null) return;
        remoteApplyTimer = window.setTimeout(() => {
          remoteApplyTimer = null;
          if (cancelled) return;
          applyingRemoteRef.current = true;
          try {
            applyYDocWorkbookToUniver({
              document: realtimeDocument,
              workbook,
              univerAPI: facade,
            });
            presence.refreshPresenceOverlays();
          } finally {
            applyingRemoteRef.current = false;
          }
        }, 0);
      };
      const updateObserver = (_update: Uint8Array, origin: unknown) => {
        if (origin === SPREADSHEET_LOCAL_ORIGIN) return;
        applyRemote();
        presence.refreshSelectedEditHistory();
        presence.refreshSelectedComments();
      };
      realtimeDocument.on("update", updateObserver);
      const unobserveEditHistory = observeSpreadsheetEditHistory(
        realtimeDocument,
        () => presence.refreshSelectedEditHistory(),
      );
      const unobserveComments = observeSpreadsheetCellComments(
        realtimeDocument,
        () => presence.refreshSelectedComments(),
      );
      const container = containerRef.current;
      container?.addEventListener(
        "pointerdown",
        selection.handleCellPointerDown,
        true,
      );
      container?.addEventListener("keydown", selection.handleCellKeyDown, true);
      container?.addEventListener(
        "beforeinput",
        selection.blockReadOnlyEdit,
        true,
      );
      container?.addEventListener("paste", selection.blockReadOnlyEdit, true);
      container?.addEventListener("drop", selection.blockReadOnlyEdit, true);
      container?.addEventListener(
        "dblclick",
        selection.blockReadOnlyEdit,
        true,
      );
      container?.addEventListener(
        "pointerup",
        selection.publishSelectionAfterInput,
      );
      container?.addEventListener(
        "keyup",
        selection.publishSelectionAfterInput,
      );
      container?.addEventListener(
        "wheel",
        presence.schedulePresenceOverlayRefresh,
        { passive: true },
      );
      window.addEventListener(
        "resize",
        presence.schedulePresenceOverlayRefresh,
      );
      const cancelReady = boot.whenRendered(() => {
        if (cancelled) return;
        setBooting(false);
        presence.schedulePresenceOverlayRefresh();
      });

      const cleanupRealtime = () => {
        cancelReady();
        publishSelectionRef.current(null);
        publishActivityRef.current(null);
        editDisposable?.dispose?.();
        editStartedDisposable?.dispose?.();
        activeSheetDisposable?.dispose?.();
        commandDisposable?.dispose?.();
        presence.disposeActiveSheetScroll();
        selection.selectionSubscription?.unsubscribe?.();
        editorBridge.editorStateSubscription?.unsubscribe?.();
        editorBridge.editorVisibleSubscription?.unsubscribe?.();
        unobserveEditHistory();
        unobserveComments();
        realtimeDocument.off("update", updateObserver);
        container?.removeEventListener(
          "pointerdown",
          selection.handleCellPointerDown,
          true,
        );
        container?.removeEventListener(
          "keydown",
          selection.handleCellKeyDown,
          true,
        );
        container?.removeEventListener(
          "beforeinput",
          selection.blockReadOnlyEdit,
          true,
        );
        container?.removeEventListener(
          "paste",
          selection.blockReadOnlyEdit,
          true,
        );
        container?.removeEventListener(
          "drop",
          selection.blockReadOnlyEdit,
          true,
        );
        container?.removeEventListener(
          "dblclick",
          selection.blockReadOnlyEdit,
          true,
        );
        container?.removeEventListener(
          "pointerup",
          selection.publishSelectionAfterInput,
        );
        container?.removeEventListener(
          "keyup",
          selection.publishSelectionAfterInput,
        );
        container?.removeEventListener(
          "wheel",
          presence.schedulePresenceOverlayRefresh,
        );
        window.removeEventListener(
          "resize",
          presence.schedulePresenceOverlayRefresh,
        );
        if (jumpToSelectionRef?.current) jumpToSelectionRef.current = null;
        localSelectionRef.current = null;
        setEditingConflictPeers([]);
        setChartOverlays([]);
        setCitationFocusOverlays([]);
        citationFocusRef.current = null;
        setSelectedEditHistory([]);
        setEditHistoryOpen(false);
        setSelectedComments([]);
        setCommentPanelOpen(false);
        setCommentDraft("");
        setSelectedCellSelection(null);
      };
      if (cancelled) {
        cleanupRealtime();
      } else {
        cleanupRef.current = cleanupRealtime;
      }
    } catch (err) {
      if (cancelled) return;
      setBootError(err instanceof Error ? err.message : String(err));
      setBooting(false);
    }
  })();

  return () => {
    cancelled = true;
    cleanupRef.current?.();
    if (remoteApplyTimer !== null) window.clearTimeout(remoteApplyTimer);
    clearFullSnapshotSyncTimerRef.current?.();
    cancelPresenceRefreshRef.current?.();
    if (snapshotRef?.current) snapshotRef.current = null;
    refreshPresenceOverlayRef.current = null;
    refreshEditingConflictRef.current = null;
    refreshEditHistoryRef.current = null;
    refreshCommentsRef.current = null;
    localSelectionRef.current = null;
    setPresenceOverlays([]);
    setChartOverlays([]);
    setEditingConflictPeers([]);
    setSelectedEditHistory([]);
    setEditHistoryOpen(false);
    setSelectedComments([]);
    setCommentPanelOpen(false);
    setCommentDraft("");
    setSelectedCellSelection(null);
    const finalize = async () => {
      try {
        univer?.dispose();
      } catch (err) {
        console.warn("Univer dispose failed", err);
      }
    };
    void finalize();
  };
}
