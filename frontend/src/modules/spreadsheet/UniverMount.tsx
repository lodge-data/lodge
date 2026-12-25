/**
 * Univer SDK mount for SpreadsheetWorkspace.
 *
 * Univer is a sizeable bundle (multi-MB after gzip), so this module
 * is dynamic-imported by ``SpreadsheetWorkspace`` only when a real
 * workbook needs to render — never on the chat pane's idle path.
 *
 * The mount lifecycle is owned by a single ``useEffect``:
 *  1. ``createUniver`` builds the Univer instance + the FUniver facade
 *     into the ref div.
 *  2. ``createWorkbook(stateJson)`` populates the sheet from the
 *     Hocuspocus/Yjs workbook materialization.
 *  3. Univer cell commands write per-cell updates back into the
 *     spreadsheet workbook Y.Doc.
 *  4. On unmount (or workspaceId change), ``univer.dispose()`` tears
 *     down listeners + DOM so a re-mount doesn't leak instances.
 *
 * The lifecycle itself lives in ``univerMountLifecycle.ts`` (plus its
 * ``univerMount*`` companion modules); this file owns the component's
 * state/refs and render tree.
 */

import { useEffect, useRef, useState } from "react";
import {
  type SpreadsheetAnchoredRange,
  type SpreadsheetPresenceOverlay,
  type SpreadsheetPresencePeer,
  type SpreadsheetPresenceSelection,
  type SpreadsheetRangeOverlay,
} from "./presenceOverlay";
import {
  SPREADSHEET_LOCAL_ORIGIN,
  addSpreadsheetCellComment,
  type SpreadsheetCellComment,
  type SpreadsheetCellEditRecord,
} from "./yjsWorkbook";
import type { SpreadsheetChartOverlay } from "./spreadsheetChartOverlays";
import { sameComments } from "./spreadsheetCollaborationFormat";
import { mountUniverWorkbook } from "./univerMountLifecycle";
import type { UniverMountProps } from "./univerMount-types";
import { UniverMountStatusOverlays } from "./UniverMountStatusOverlays";
import { UniverMountCollaborationPanel } from "./UniverMountCollaborationPanel";
import { UniverMountChartAndCitationOverlays } from "./UniverMountChartAndCitationOverlays";
import { UniverMountPresenceOverlayLayer } from "./UniverMountPresenceOverlayLayer";
import { useI18n } from "@/lib/i18n";

export type { UniverMountProps } from "./univerMount-types";

export function UniverMount({
  workspaceId,
  initialStateJson,
  onSaved,
  onReady,
  realtimeDocument,
  realtimeSynced,
  peers,
  localUser,
  publishSelection,
  publishActivity,
  jumpToSelectionRef,
  snapshotRef,
  suppressAutosaveRef,
  readOnly = false,
}: UniverMountProps) {
  const { locale } = useI18n();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);
  const [booting, setBooting] = useState(true);
  const [presenceOverlays, setPresenceOverlays] = useState<
    SpreadsheetPresenceOverlay[]
  >([]);
  const [chartOverlays, setChartOverlays] = useState<SpreadsheetChartOverlay[]>(
    [],
  );
  const [citationFocusOverlays, setCitationFocusOverlays] = useState<
    SpreadsheetRangeOverlay[]
  >([]);
  const [editingConflictPeers, setEditingConflictPeers] = useState<
    SpreadsheetPresencePeer[]
  >([]);
  const [selectedEditHistory, setSelectedEditHistory] = useState<
    SpreadsheetCellEditRecord[]
  >([]);
  const [editHistoryOpen, setEditHistoryOpen] = useState(false);
  const [selectedComments, setSelectedComments] = useState<
    SpreadsheetCellComment[]
  >([]);
  const [commentPanelOpen, setCommentPanelOpen] = useState(false);
  const [commentDraft, setCommentDraft] = useState("");
  const [selectedCellSelection, setSelectedCellSelection] =
    useState<SpreadsheetPresenceSelection | null>(null);
  const peersRef = useRef(peers);
  const publishSelectionRef = useRef(publishSelection);
  const publishActivityRef = useRef(publishActivity);
  const localUserRef = useRef(localUser);
  const localSelectionRef = useRef<SpreadsheetPresenceSelection | null>(null);
  const citationFocusRef = useRef<SpreadsheetAnchoredRange | null>(null);
  const refreshPresenceOverlayRef = useRef<(() => void) | null>(null);
  const refreshEditingConflictRef = useRef<(() => void) | null>(null);
  const refreshEditHistoryRef = useRef<(() => void) | null>(null);
  const refreshCommentsRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    peersRef.current = peers;
    refreshPresenceOverlayRef.current?.();
    refreshEditingConflictRef.current?.();
  }, [peers]);

  useEffect(() => {
    publishSelectionRef.current = publishSelection;
  }, [publishSelection]);

  useEffect(() => {
    publishActivityRef.current = publishActivity;
  }, [publishActivity]);

  useEffect(() => {
    localUserRef.current = localUser;
  }, [localUser]);

  // Hold the latest ``onSaved`` callback in a ref so the mount effect
  // doesn't list it as a dependency. Listing the prop directly would
  // tear down + remount Univer (a multi-second async boot) every time
  // the parent re-renders with a new arrow-function reference.
  const onSavedRef = useRef(onSaved);
  useEffect(() => {
    onSavedRef.current = onSaved;
  }, [onSaved]);

  // ``initialStateJson`` is a mount-time seed only. Callers should
  // bump the ``key`` prop on this component when they want a real
  // reload (the existing ``${workspace.id}:${reloadKey}`` pattern in
  // SpreadsheetWorkspace already does that). Keeping the prop out of
  // the effect's dep array prevents an accidental dispose+remount on
  // a background refetch that returns equivalent JSON in a fresh
  // object reference.
  const seedRef = useRef(initialStateJson);

  useEffect(() => {
    if (!containerRef.current || !realtimeDocument || !realtimeSynced) return;
    return mountUniverWorkbook({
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
    });
  }, [
    jumpToSelectionRef,
    realtimeDocument,
    realtimeSynced,
    readOnly,
    locale,
    snapshotRef,
    suppressAutosaveRef,
    workspaceId,
  ]);

  useEffect(() => {
    if (!booting && !bootError) onReady?.();
  }, [booting, bootError, onReady]);

  const submitComment = () => {
    if (!realtimeDocument || !selectedCellSelection) return;
    const comment = addSpreadsheetCellComment(
      realtimeDocument,
      selectedCellSelection,
      {
        userId: localUserRef.current.userId,
        name: localUserRef.current.name,
      },
      commentDraft,
      { origin: SPREADSHEET_LOCAL_ORIGIN },
    );
    if (!comment) return;
    setCommentDraft("");
    setCommentPanelOpen(true);
    setSelectedComments((current) =>
      sameComments(current, [...current, comment])
        ? current
        : [...current, comment],
    );
    refreshCommentsRef.current?.();
  };

  const dismissCitationFocus = () => {
    citationFocusRef.current = null;
    setCitationFocusOverlays([]);
    refreshPresenceOverlayRef.current?.();
  };

  return (
    // Keep Univer's canvas gestures from chaining into adjacent workspace
    // panes. The viewport-level boundary in index.css separately prevents
    // browser history navigation when any Lodge surface reaches an edge.
    <div className="ph-no-capture relative h-full w-full overflow-hidden overscroll-contain">
      <UniverMountStatusOverlays
        booting={booting}
        bootError={bootError}
        readOnly={readOnly}
        editingConflictPeers={editingConflictPeers}
      />
      <UniverMountCollaborationPanel
        readOnly={readOnly}
        selectedCellSelection={selectedCellSelection}
        selectedEditHistory={selectedEditHistory}
        selectedComments={selectedComments}
        editHistoryOpen={editHistoryOpen}
        setEditHistoryOpen={setEditHistoryOpen}
        commentPanelOpen={commentPanelOpen}
        setCommentPanelOpen={setCommentPanelOpen}
        commentDraft={commentDraft}
        setCommentDraft={setCommentDraft}
        submitComment={submitComment}
      />
      <UniverMountChartAndCitationOverlays
        chartOverlays={chartOverlays}
        citationFocusOverlays={citationFocusOverlays}
        readOnly={readOnly}
        dismissCitationFocus={dismissCitationFocus}
      />
      <UniverMountPresenceOverlayLayer presenceOverlays={presenceOverlays} />
      <div
        ref={containerRef}
        className="h-full w-full"
        data-testid="univer-container"
      />
    </div>
  );
}

export default UniverMount;
