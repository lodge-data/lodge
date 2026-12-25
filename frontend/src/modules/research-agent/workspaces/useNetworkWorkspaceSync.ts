/**
 * Composes the two halves of ``NetworkWorkspace`` state sync:
 * ``useNetworkWorkspaceIdentity`` (workspace row + arrow-replay
 * resync) and ``useNetworkWorkspacePersistence`` (pane handles,
 * commit path, settings PATCH queue, push effects). Kept as a single
 * entry point so ``NetworkWorkspace.tsx`` doesn't need to know how
 * the sync state is internally partitioned.
 */

import type { MutableRefObject } from "react";
import { useCallback } from "react";
import { stableStringify } from "@/hooks/useWorkspaceTabs";
import { useNetworkWorkspaceIdentity } from "./useNetworkWorkspaceIdentity";
import { useNetworkWorkspacePersistence } from "./useNetworkWorkspacePersistence";

interface UseNetworkWorkspaceSyncParams {
  initialData: Record<string, unknown> | null;
  projectId: string | null | undefined;
  pushSnapshot?: (data: Record<string, unknown>) => void;
  contextRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
}

export function useNetworkWorkspaceSync({
  initialData,
  projectId,
  pushSnapshot,
  contextRef,
}: UseNetworkWorkspaceSyncParams) {
  const identity = useNetworkWorkspaceIdentity({ initialData, projectId });
  const persistence = useNetworkWorkspacePersistence({
    initialSnapshot: identity.initialSnapshot,
    graphs: identity.graphs,
    setGraphs: identity.setGraphs,
    workspaceId: identity.workspaceId,
    workspaceName: identity.workspaceName,
    situation: identity.situation,
    setSituation: identity.setSituation,
    situationDismissed: identity.situationDismissed,
    setSituationDismissed: identity.setSituationDismissed,
    setWorkspaceName: identity.setWorkspaceName,
    publicationMode: identity.publicationMode,
    pendingCommandsRef: identity.pendingCommandsRef,
    lastAppliedKey: identity.lastAppliedKey,
    setLastAppliedKey: identity.setLastAppliedKey,
    incomingAppliedAtRef: identity.incomingAppliedAtRef,
    selfPushed: identity.selfPushed,
    lastPersistedSettingsKeyRef: identity.lastPersistedSettingsKeyRef,
    persistSettingsInFlightRef: identity.persistSettingsInFlightRef,
    pendingSettingsRef: identity.pendingSettingsRef,
    paneHandlesRef: identity.paneHandlesRef,
    activePaneIndex: identity.activePaneIndex,
    pushSnapshot,
    contextRef,
  });

  // True when ``settings`` carry nothing newer than this tab holds: exactly
  // what it last saved, or anything at all while one of its own saves is
  // still in flight or queued, since that save is newer and lands over it.
  // The live channel announces every save, this tab's own included, and
  // re-applying our own save rebuilt every pane and reloaded the map a few
  // seconds after each click.
  const {
    lastPersistedSettingsKeyRef,
    persistSettingsInFlightRef,
    pendingSettingsRef,
  } = identity;
  const isOwnSavedSettings = useCallback(
    (settings: Record<string, unknown>) =>
      persistSettingsInFlightRef.current ||
      pendingSettingsRef.current !== null ||
      stableStringify(settings) === lastPersistedSettingsKeyRef.current,
    [lastPersistedSettingsKeyRef, pendingSettingsRef, persistSettingsInFlightRef],
  );

  return {
    initialSnapshot: identity.initialSnapshot,
    graphs: identity.graphs,
    workspaceId: identity.workspaceId,
    workspaceName: identity.workspaceName,
    setWorkspaceName: identity.setWorkspaceName,
    situation: identity.situation,
    situationDismissed: identity.situationDismissed,
    publicationMode: identity.publicationMode,
    activePaneIndex: identity.activePaneIndex,
    setActivePaneIndex: identity.setActivePaneIndex,
    paneHandlesRef: identity.paneHandlesRef,
    handlePaneHandle: persistence.handlePaneHandle,
    dispatchPerPane: persistence.dispatchPerPane,
    commitGraphs: persistence.commitGraphs,
    clearPendingCommands: persistence.clearPendingCommands,
    captureSnapshot: persistence.captureSnapshot,
    commitSituation: persistence.commitSituation,
    commitSituationDismissed: persistence.commitSituationDismissed,
    handleSourceChangeAt: persistence.handleSourceChangeAt,
    handleAddGraph: persistence.handleAddGraph,
    handleCloseAt: persistence.handleCloseAt,
    isOwnSavedSettings,
  };
}

export type NetworkWorkspaceSync = ReturnType<typeof useNetworkWorkspaceSync>;
