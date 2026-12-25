/**
 * SpreadsheetWorkspace — embed surface for a spreadsheet workspace.
 *
 * Mounts at two call sites:
 *  - ``/projects/:pid/workspaces/spreadsheet/:wid/standalone`` (the
 *    generic standalone dispatcher routes here via WORKSPACE_RENDERERS)
 *  - The chat ``WorkspacePanel`` when active workspace switches to
 *    "spreadsheet"
 *
 * The Univer SDK that does the actual rendering is dynamic-imported
 * by ``UniverMount`` so it doesn't sit in the main bundle for chat
 * sessions that never open a spreadsheet. Realtime connection state,
 * Materialize, Sync-from-source, and reload all hang off this shell
 * so the DOM contract for the registry-driven dispatcher stays tight.
 */

import { IconAlertTriangle, IconLoader2 } from "@tabler/icons-react";
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MutableRefObject,
} from "react";
import { toast } from "sonner";
import { getViewAs } from "@/api/viewAs";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import {
  getSpreadsheetWorkspace,
  materializeSpreadsheetWorkspace,
  reseedSpreadsheetWorkspace,
  type SpreadsheetWorkspace as SpreadsheetWorkspaceRow,
} from "./api";
import { readLodgeCustomSlot } from "./customLodge";
import { ServerBackedUniverView } from "./ServerBackedUniverView";
import { SpreadsheetWorkspaceSkeleton } from "./SpreadsheetWorkspaceSkeleton";
import {
  useSpreadsheetPresence,
  type SpreadsheetPresencePeer,
  type SpreadsheetPresenceSelection,
} from "./useSpreadsheetPresence";
import { selectionForSpreadsheetPresencePeer } from "./presenceOverlay";
import { useSpreadsheetSourceNavigation } from "./useSpreadsheetSourceNavigation";
import { SpreadsheetPickModeBanner } from "@/modules/lineage/SpreadsheetPickModeBanner";
import { usePickMode } from "@/modules/lineage/usePickMode";
import { PublishDialog } from "@/modules/publishing/PublishDialog";
import { SpreadsheetWorkspaceHeader } from "./SpreadsheetWorkspaceHeader";

import type { WorkspaceCommandHandler } from "@/modules/research-agent/workspaceCommandTypes";
import { useI18n } from "@/lib/i18n";

const UniverMount = lazy(() =>
  import("./UniverMount").then((m) => ({ default: m.UniverMount })),
);

interface SpreadsheetWorkspaceProps {
  initialData: Record<string, unknown> | null;
  commandRef?: MutableRefObject<WorkspaceCommandHandler | null>;
  contextRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  pushSnapshot?: (data: Record<string, unknown>) => void;
}

export function SpreadsheetWorkspace({
  initialData,
  commandRef,
  contextRef,
  pushSnapshot,
}: SpreadsheetWorkspaceProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const workspaceId =
    typeof initialData?.workspace_id === "string"
      ? initialData.workspace_id
      : typeof initialData?.workspaceId === "string"
        ? initialData.workspaceId
        : null;

  const [workspace, setWorkspace] = useState<SpreadsheetWorkspaceRow | null>(
    null,
  );
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [realtimeResetKey, setRealtimeResetKey] = useState(0);
  const [readyWorkbookKey, setReadyWorkbookKey] = useState<string | null>(null);
  const workbookKey = `${workspaceId}:${reloadKey}`;
  const handleWorkbookReady = useCallback(() => {
    setReadyWorkbookKey(workbookKey);
  }, [workbookKey]);
  const [materializing, setMaterializing] = useState(false);
  const [reseeding, setReseeding] = useState(false);
  const [publishOpen, setPublishOpen] = useState(false);
  const entitlements = useProjectEntitlements(workspace?.project_id);
  // A view-as session saves nothing, so its workbook is read only.
  const canEdit = entitlements.has("asset.write.content") && !getViewAs();
  const canPublish = entitlements.has("publication.create");
  // Flipped to ``true`` while a Sync-from-source is in flight or
  // about to remount UniverMount via the keyed-remount pattern.
  // UniverMount checks this before publishing local Yjs mutations so
  // a stale workbook snapshot can't clobber freshly-reseeded state.
  const suppressAutosaveRef = useRef(false);
  const workbookSnapshotRef = useRef<(() => Record<string, unknown>) | null>(
    null,
  );
  const jumpToPresenceSelectionRef = useRef<
    ((selection: SpreadsheetPresenceSelection) => void) | null
  >(null);

  const {
    state: presence,
    localUser: presenceLocalUser,
    publishSelection: rawPublishSelection,
    publishActivity,
  } = useSpreadsheetPresence(workspaceId, realtimeResetKey, !canEdit);

  // Pick mode: when the URL carries cite-pick params, the user is
  // here to click cells and complete a citation. We capture local
  // Univer selection into ``localSelection`` and surface it in
  // ``SpreadsheetPickModeBanner`` so the user can hit "Cite selection"
  // without ever typing an A1 address.
  //
  // The hook is called above the conditional returns so the early
  // ``return`` for the loading state doesn't violate Hooks rules.
  const pickMode = usePickMode(
    "spreadsheet_workspace",
    workspaceId ?? undefined,
  );
  const [localSelection, setLocalSelection] =
    useState<SpreadsheetPresenceSelection | null>(null);
  // Wrap the presence publisher so every selection change UniverMount
  // reports also flows into our local state for the pick banner. Same
  // callback identity for UniverMount (memoized) so the ``key``-based
  // remount logic upstream isn't disturbed by a new function reference
  // each render.
  const publishSelection = useCallback(
    (selection: SpreadsheetPresenceSelection | null) => {
      setLocalSelection(selection);
      rawPublishSelection(selection);
    },
    [rawPublishSelection],
  );

  const handlePresenceJump = useCallback((peer: SpreadsheetPresencePeer) => {
    const selection = selectionForSpreadsheetPresencePeer(peer);
    if (selection) jumpToPresenceSelectionRef.current?.(selection);
  }, []);

  const lodgeCustom = useMemo(
    () => readLodgeCustomSlot(workspace?.state_json),
    [workspace?.state_json],
  );
  const dataTableId = lodgeCustom.data_table_id;
  const isServerBacked =
    lodgeCustom.view_mode === "server_backed" && dataTableId !== null;
  const sourceNavigationNotice = useSpreadsheetSourceNavigation({
    tableId: dataTableId,
    serverBacked: isServerBacked,
    ready: readyWorkbookKey === workbookKey,
    workbookKey,
    snapshotRef: workbookSnapshotRef,
    jumpRef: jumpToPresenceSelectionRef,
  });

  useEffect(() => {
    if (!workspaceId) return;
    // ``apiFetch`` coalesces in-flight GETs by URL, which means
    // passing an AbortSignal here would chain every concurrent
    // caller's lifetime to the first one — when our first mount's
    // cleanup aborts, the shared promise rejects and every later
    // caller sees an AbortError they did not request. A simple
    // ``cancelled`` flag avoids the shared-signal trap entirely.
    let cancelled = false;
    setWorkspace(null);
    setLoadError(null);
    getSpreadsheetWorkspace(workspaceId)
      .then((row) => {
        if (cancelled) return;
        setWorkspace(row);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setLoadError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId, reloadKey]);

  // One-shot snapshot on workspace open. The workbook content lives
  // in state_json; the snapshot only needs the pointer so arrow-replay
  // can re-open the right workspace.
  useEffect(() => {
    if (!pushSnapshot || !workspaceId) return;
    pushSnapshot({ workspace_id: workspaceId });
  }, [pushSnapshot, workspaceId]);

  // Expose the workspace pointer to the agent's context gatherer.
  // Mirrors the data-analysis pattern so the chat agent can address
  // the open workspace by id without peeking at the URL.
  useEffect(() => {
    if (!contextRef) return;
    contextRef.current = () => ({
      type: "spreadsheet",
      workspace_id: workspaceId,
      workspace_name: workspace?.name ?? null,
      realtime_status: presence.status,
      realtime_synced: presence.synced,
    });
    return () => {
      if (contextRef) contextRef.current = null;
    };
  }, [
    contextRef,
    presence.status,
    presence.synced,
    workspaceId,
    workspace?.name,
  ]);

  // No agent commands routed inline yet. The control tool path lands
  // edits via PATCH; the agent doesn't need a frontend bridge for
  // mutation. Wire a no-op so old snapshots don't explode.
  useEffect(() => {
    if (!commandRef) return;
    commandRef.current = async () => {
      // intentionally empty — agent edits go through the backend
      // control tool, not a frontend command channel.
    };
    return () => {
      if (commandRef) commandRef.current = null;
    };
  }, [commandRef]);

  const handleReseed = useCallback(async () => {
    if (!workspaceId || !workspace) return;
    if (workspace.data_source_kind !== "datatable") {
      toast.error(
        i18nT("Only DataTable-bound spreadsheets can be synced from source."),
      );
      return;
    }
    const confirmed = window.confirm(
      i18nT(
        "Sync from source will overwrite your current workbook with the bound DataTable's rows. Any unsaved cell edits will be lost. Continue?",
      ),
    );
    if (!confirmed) return;
    setReseeding(true);
    // Block the UniverMount from publishing its current (about-to-be-
    // stale) snapshot. Stays true through the unmount triggered by
    // the reloadKey bump; the new mount sees a fresh ref and clears
    // it on its next tick.
    suppressAutosaveRef.current = true;
    try {
      const updated = await reseedSpreadsheetWorkspace(workspaceId);
      setWorkspace(updated);
      setReloadKey((k) => k + 1);
      setRealtimeResetKey((k) => k + 1);
      toast.success(i18nT("Synced from source DataTable."));
    } catch (err) {
      toast.error(
        err instanceof Error
          ? i18nT("Sync failed: {value0}", { value0: err.message })
          : i18nT("Sync failed"),
      );
    } finally {
      setReseeding(false);
      // Re-enable local publishing on the next microtask so the just-mounted
      // Univer's first edit lands. The new mount has its own
      // ``cancelled`` / ``pendingSave`` locals that start clean —
      // we're only un-gating the suppress check.
      queueMicrotask(() => {
        suppressAutosaveRef.current = false;
      });
    }
  }, [workspaceId, workspace, i18nT]);

  const handleMaterialize = useCallback(async () => {
    if (!workspaceId || !workspace) return;
    if (isServerBacked) {
      toast.error(
        i18nT("Large source-backed tables are read-only in this view."),
      );
      return;
    }
    if (workspace.data_source_kind !== "datatable") {
      toast.error(
        i18nT("Bind this spreadsheet to a DataTable before materializing."),
      );
      return;
    }
    setMaterializing(true);
    try {
      const visibleState = workbookSnapshotRef.current?.();
      const result = await materializeSpreadsheetWorkspace(
        workspaceId,
        visibleState,
      );
      toast.success(
        i18nT(
          "{count, plural, one {Materialized # row into the bound DataTable.} other {Materialized # rows into the bound DataTable.}}",
          { count: result.row_count },
        ),
      );
    } catch (err) {
      toast.error(
        err instanceof Error
          ? i18nT("Materialize failed: {value0}", { value0: err.message })
          : i18nT("Materialize failed"),
      );
    } finally {
      setMaterializing(false);
    }
  }, [workspaceId, workspace, isServerBacked, i18nT]);

  if (!workspaceId) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {i18nT("No spreadsheet selected.")}
      </div>
    );
  }
  if (loadError) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-destructive">
        <IconAlertTriangle className="mr-2 h-4 w-4" />
        {i18nRich("Failed to load spreadsheet: {value0}", {
          value0: loadError,
        })}
      </div>
    );
  }
  if (!workspace) {
    return <SpreadsheetWorkspaceSkeleton />;
  }

  const isBound = workspace.data_source_kind === "datatable";

  return (
    <div className="flex h-full flex-col">
      <SpreadsheetWorkspaceHeader
        workspaceId={workspaceId}
        name={workspace.name}
        description={workspace.description}
        peers={presence.peers}
        onJumpToPeer={handlePresenceJump}
        canPublish={canPublish}
        canEdit={canEdit}
        isBound={isBound}
        isServerBacked={isServerBacked}
        reseeding={reseeding}
        materializing={materializing}
        onPublish={() => setPublishOpen(true)}
        onReload={() => {
          setReloadKey((key) => key + 1);
          setRealtimeResetKey((key) => key + 1);
        }}
        onReseed={handleReseed}
        onMaterialize={handleMaterialize}
      />
      {sourceNavigationNotice ? (
        <div
          role="status"
          className="shrink-0 border-b px-3 py-1 text-xs text-muted-foreground"
        >
          {i18nT(sourceNavigationNotice)}
        </div>
      ) : null}
      {pickMode && !isServerBacked ? (
        <SpreadsheetPickModeBanner
          pickMode={pickMode}
          selection={localSelection}
          workbookSnapshotRef={workbookSnapshotRef}
        />
      ) : null}
      <div className="flex min-h-0 flex-1 flex-col">
        <div className="min-h-0 min-w-0 flex-1">
          {isServerBacked && dataTableId ? (
            <ServerBackedUniverView
              key={`${workspace.id}:${reloadKey}`}
              tableId={dataTableId}
              workbookName={workspace.name}
              expectedTotalRows={lodgeCustom.total_rows}
              expectedColumns={lodgeCustom.columns}
              snapshotRef={workbookSnapshotRef}
              jumpToSelectionRef={jumpToPresenceSelectionRef}
              onReady={handleWorkbookReady}
            />
          ) : presence.error && !presence.synced ? (
            <div
              role="alert"
              className="flex h-full items-center justify-center px-3 text-sm text-destructive"
            >
              {i18nRich("Failed to load spreadsheet: {value0}", {
                value0: presence.error,
              })}
            </div>
          ) : (
            <Suspense fallback={<UniverFallback />}>
              <UniverMount
                key={`${workspace.id}:${reloadKey}`}
                workspaceId={workspace.id}
                initialStateJson={workspace.state_json}
                onReady={handleWorkbookReady}
                realtimeDocument={presence.document}
                realtimeSynced={presence.synced}
                peers={presence.peers}
                localUser={presenceLocalUser}
                publishSelection={publishSelection}
                publishActivity={publishActivity}
                jumpToSelectionRef={jumpToPresenceSelectionRef}
                snapshotRef={workbookSnapshotRef}
                suppressAutosaveRef={suppressAutosaveRef}
                readOnly={!canEdit}
              />
            </Suspense>
          )}
        </div>
      </div>
      {canPublish ? (
        <PublishDialog
          open={publishOpen}
          onOpenChange={setPublishOpen}
          projectId={workspace.project_id}
          sourceType="spreadsheet"
          sourceId={workspace.id}
          sourceName={workspace.name}
        />
      ) : null}
    </div>
  );
}

function UniverFallback() {
  const { rich: i18nRich } = useI18n();
  return (
    <div className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
      <IconLoader2 className="h-4 w-4 animate-spin" />
      {i18nRich("Loading spreadsheet engine…")}
    </div>
  );
}
