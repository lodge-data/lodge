import type { SpreadsheetChartOverlay } from "./spreadsheetChartOverlays";
import type {
  SpreadsheetCellComment,
  SpreadsheetCellEditRecord,
} from "./yjsWorkbook";
import type { MutableRefObject } from "react";
import type * as Y from "yjs";
import type { SpreadsheetPresenceLocalUser } from "./useSpreadsheetPresence";
import type {
  SpreadsheetAnchoredRange,
  SpreadsheetPresenceOverlay,
  SpreadsheetRangeOverlay,
  SpreadsheetPresenceActivity,
  SpreadsheetPresencePeer,
  SpreadsheetPresenceSelection,
} from "./presenceOverlay";
import type {
  UniverApiFacade,
  UniverWorkbookFacade,
} from "./yjsWorkbook-types";

export interface UniverMountProps {
  workspaceId: string;
  // Snapshot the workbook should boot with. Mutating this in place
  // would not reach Univer; pass a fresh object on reload.
  initialStateJson: Record<string, unknown>;
  // Notified when an edit is confirmed and the save lands. Lets the
  // outer component flip a "saved at" indicator if it wants one.
  onSaved?: () => void;
  onReady?: () => void;
  realtimeDocument: Y.Doc | null;
  realtimeSynced: boolean;
  peers: SpreadsheetPresencePeer[];
  localUser: SpreadsheetPresenceLocalUser;
  publishSelection: (selection: SpreadsheetPresenceSelection | null) => void;
  publishActivity: (activity: SpreadsheetPresenceActivity | null) => void;
  // Cross-workspace filter publish hook. Called whenever
  // the user's selection changes; receives the underlying
  // ``__row_id`` values for the selected data rows (header row
  jumpToSelectionRef?: MutableRefObject<
    ((selection: SpreadsheetPresenceSelection) => void) | null
  >;
  snapshotRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  // When the parent flips this ref to ``true``, the mount stops
  // publishing local workbook mutations.
  // The Sync-from-source flow uses it to prevent a stale workbook
  // snapshot from clobbering a freshly-reseeded realtime Y.Doc
  // between the reseed POST landing and the keyed remount.
  suppressAutosaveRef?: MutableRefObject<boolean>;
  readOnly?: boolean;
}

/**
 * Shape of a mounted Univer workbook facade. Reuses ``UniverWorkbookFacade``
 * (already the shape ``applyYDocWorkbookToUniver`` requires) so the same
 * ``workbook`` value flows through both ``UniverMount``'s own wiring and
 * the yjs<->Univer sync helpers without a cast.
 */
export type UniverMountWorkbookFacade = UniverWorkbookFacade;

export interface UniverMountCommandExecutedEvent {
  id?: string;
  params?: unknown;
  options?: { fromSpreadsheetRealtime?: boolean };
}

/**
 * Phantom-typed event token: carries the handler's param type without
 * requiring a real value at that type. Lets ``UniverMountFacade.addEvent``
 * infer the right handler signature per ``Event.*`` token, mirroring how
 * Univer's own overloaded facade type behaves.
 */
export interface UniverMountEventToken<TParams> {
  readonly __univerMountEventParams?: TParams;
}

/**
 * Shape of the Univer API facade (``univerAPI``), covering the members
 * ``UniverMount`` calls directly plus ``UniverApiFacade`` (already the
 * shape ``applyYDocWorkbookToUniver`` requires for its ``univerAPI``
 * argument), so the same ``facade`` value flows through both without a
 * cast.
 */
export interface UniverMountFacade extends UniverApiFacade {
  createWorkbook: (seed: unknown) => UniverMountWorkbookFacade | null;
  addEvent: <TParams>(
    event: UniverMountEventToken<TParams>,
    handler: (params: TParams) => void,
  ) => { dispose?: () => void } | undefined;
  Event: {
    SheetEditStarted: UniverMountEventToken<unknown>;
    SheetEditEnded: UniverMountEventToken<unknown>;
    ActiveSheetChanged: UniverMountEventToken<unknown>;
    CommandExecuted: UniverMountEventToken<UniverMountCommandExecutedEvent>;
  };
}

export interface UniverMountLifecycleParams {
  containerRef: MutableRefObject<HTMLDivElement | null>;
  workspaceId: string;
  realtimeDocument: Y.Doc;
  readOnly: boolean;
  locale: string;
  seedRef: MutableRefObject<Record<string, unknown>>;
  jumpToSelectionRef?: MutableRefObject<
    ((selection: SpreadsheetPresenceSelection) => void) | null
  >;
  snapshotRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  suppressAutosaveRef?: MutableRefObject<boolean>;
  onSavedRef: MutableRefObject<(() => void) | undefined>;
  peersRef: MutableRefObject<SpreadsheetPresencePeer[]>;
  publishSelectionRef: MutableRefObject<
    (selection: SpreadsheetPresenceSelection | null) => void
  >;
  publishActivityRef: MutableRefObject<
    (activity: SpreadsheetPresenceActivity | null) => void
  >;
  localUserRef: MutableRefObject<SpreadsheetPresenceLocalUser>;
  localSelectionRef: MutableRefObject<SpreadsheetPresenceSelection | null>;
  citationFocusRef: MutableRefObject<SpreadsheetAnchoredRange | null>;
  refreshPresenceOverlayRef: MutableRefObject<(() => void) | null>;
  refreshEditingConflictRef: MutableRefObject<(() => void) | null>;
  refreshEditHistoryRef: MutableRefObject<(() => void) | null>;
  refreshCommentsRef: MutableRefObject<(() => void) | null>;
  setBootError: (error: string | null) => void;
  setBooting: (booting: boolean) => void;
  setPresenceOverlays: (overlays: SpreadsheetPresenceOverlay[]) => void;
  setChartOverlays: (overlays: SpreadsheetChartOverlay[]) => void;
  setCitationFocusOverlays: (overlays: SpreadsheetRangeOverlay[]) => void;
  setEditingConflictPeers: (
    updater:
      | SpreadsheetPresencePeer[]
      | ((current: SpreadsheetPresencePeer[]) => SpreadsheetPresencePeer[]),
  ) => void;
  setSelectedEditHistory: (
    updater:
      | SpreadsheetCellEditRecord[]
      | ((current: SpreadsheetCellEditRecord[]) => SpreadsheetCellEditRecord[]),
  ) => void;
  setEditHistoryOpen: (open: boolean) => void;
  setSelectedComments: (
    updater:
      | SpreadsheetCellComment[]
      | ((current: SpreadsheetCellComment[]) => SpreadsheetCellComment[]),
  ) => void;
  setCommentPanelOpen: (open: boolean) => void;
  setCommentDraft: (draft: string) => void;
  setSelectedCellSelection: (
    selection: SpreadsheetPresenceSelection | null,
  ) => void;
}
