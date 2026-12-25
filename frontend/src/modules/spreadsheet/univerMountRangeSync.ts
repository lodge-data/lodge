import type { MutableRefObject } from "react";
import type * as Y from "yjs";
import {
  SPREADSHEET_LOCAL_ORIGIN,
  recordSpreadsheetCellEditHistory,
  rangesFromSheetEditParams,
  syncWorkbookRangesToYDoc,
  syncWorkbookSnapshotToYDoc,
} from "./yjsWorkbook";
import { editHistorySignature } from "./spreadsheetCollaborationFormat";
import type { SpreadsheetPresenceLocalUser } from "./useSpreadsheetPresence";

export interface UniverMountRangeSyncParams {
  realtimeDocument: Y.Doc;
  snapshot: () => Record<string, unknown>;
  isCancelled: () => boolean;
  applyingRemoteRef: { current: boolean };
  suppressAutosaveRef?: MutableRefObject<boolean>;
  localUserRef: MutableRefObject<SpreadsheetPresenceLocalUser>;
  onSavedRef: MutableRefObject<(() => void) | undefined>;
  refreshSelectedEditHistory: () => void;
}

export interface UniverMountRangeSync {
  publishRanges: (ranges: ReturnType<typeof rangesFromSheetEditParams>) => void;
  scheduleFullSnapshotSync: () => void;
  clearFullSnapshotSyncTimer: () => void;
}

/**
 * Groups the realtime range-sync closures the Univer mount effect
 * wires up once the workbook facade is available. Extracted verbatim
 * from the mount effect.
 */
export function createUniverMountRangeSync(
  params: UniverMountRangeSyncParams,
): UniverMountRangeSync {
  const {
    realtimeDocument,
    snapshot,
    isCancelled,
    applyingRemoteRef,
    suppressAutosaveRef,
    localUserRef,
    onSavedRef,
    refreshSelectedEditHistory,
  } = params;

  let lastRecordedHistory: {
    signature: string;
    recordedAtMs: number;
  } | null = null;
  let fullSyncTimer: number | null = null;

  const publishRanges = (
    ranges: ReturnType<typeof rangesFromSheetEditParams>,
  ) => {
    if (isCancelled() || applyingRemoteRef.current || suppressAutosaveRef?.current)
      return;
    const currentSnapshot = snapshot();
    syncWorkbookRangesToYDoc(
      realtimeDocument,
      currentSnapshot,
      ranges,
      SPREADSHEET_LOCAL_ORIGIN,
    );
    const signature = editHistorySignature(currentSnapshot, ranges);
    const now = Date.now();
    if (
      signature &&
      (!lastRecordedHistory ||
        lastRecordedHistory.signature !== signature ||
        now - lastRecordedHistory.recordedAtMs > 1000)
    ) {
      lastRecordedHistory = { signature, recordedAtMs: now };
      recordSpreadsheetCellEditHistory(
        realtimeDocument,
        ranges,
        {
          userId: localUserRef.current.userId,
          name: localUserRef.current.name,
        },
        { origin: SPREADSHEET_LOCAL_ORIGIN },
      );
      refreshSelectedEditHistory();
    }
    onSavedRef.current?.();
  };

  const scheduleFullSnapshotSync = () => {
    if (fullSyncTimer !== null) window.clearTimeout(fullSyncTimer);
    fullSyncTimer = window.setTimeout(() => {
      fullSyncTimer = null;
      if (isCancelled() || applyingRemoteRef.current || suppressAutosaveRef?.current)
        return;
      syncWorkbookSnapshotToYDoc(realtimeDocument, snapshot(), {
        replaceCells: true,
        origin: SPREADSHEET_LOCAL_ORIGIN,
      });
      onSavedRef.current?.();
    }, 50);
  };

  const clearFullSnapshotSyncTimer = () => {
    if (fullSyncTimer !== null) window.clearTimeout(fullSyncTimer);
  };

  return { publishRanges, scheduleFullSnapshotSync, clearFullSnapshotSyncTimer };
}
