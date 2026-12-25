/**
 * Chat-embedded network analysis workspace. Reuses ``NetworkSurface``
 * (the same component that powers the ``/network`` route) so the
 * workspace panel in the morphing UI has full feature parity:
 * dataset switcher, up-to-four-pane compare grid, filter sidebar,
 * entity detail panel, stats bar, context menu.
 *
 * The surface is controlled — this file owns the ``graphs`` list in
 * state (via ``useNetworkWorkspaceSync``) and persists every change
 * via ``pushSnapshot`` so arrow-replay restores the exact set of
 * panes the user was viewing. Seed + replay payloads use the shared
 * graphs encoding from ``graphsUrl``.
 *
 * Workspace identity (``workspace_id``) lives alongside the graphs
 * list and drives the workspace name in the header plus the Publish
 * button's ``source_id``. Opening from the picker with no
 * ``workspace_id`` keeps the ephemeral path — full surface features
 * except the workspace-level header/Publish.
 */

import type { MutableRefObject } from "react";
import { useRef, useState } from "react";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { useI18n } from "@/lib/i18n";
import { NetworkSurface } from "@/modules/network-analysis/NetworkSurface";
import { PublishDialog } from "@/modules/publishing/PublishDialog";
import type { WorkspaceCommandResult } from "../workspaceCommandTypes";
import { NetworkWorkspaceHeader } from "./NetworkWorkspaceHeader";
import { SituationStrip } from "./SituationStrip";
import { useNetworkWorkspaceCommandDispatch } from "./useNetworkWorkspaceCommandDispatch";
import { useNetworkWorkspaceSync } from "./useNetworkWorkspaceSync";
import { useNetworkWorkspaceRealtime } from "./useNetworkWorkspaceRealtime";

interface NetworkWorkspaceProps {
  initialData: Record<string, unknown> | null;
  commandRef?: MutableRefObject<
    ((
      command: Record<string, unknown>,
    ) => Promise<void | WorkspaceCommandResult> | void | WorkspaceCommandResult) | null
  >;
  contextRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  pushSnapshot?: (data: Record<string, unknown>) => void;
}

export function NetworkWorkspace({
  initialData,
  commandRef,
  contextRef,
  pushSnapshot,
}: NetworkWorkspaceProps) {
  const { t: i18nT } = useI18n();
  const { activeProjectId: projectId } = useActiveProject();
  const entitlements = useProjectEntitlements(projectId);
  const canEdit = entitlements.has("asset.write.content");
  const [publishOpen, setPublishOpen] = useState(false);
  const [citationOpen, setCitationOpen] = useState(false);
  const [restoredSnapshot, setRestoredSnapshot] = useState<Record<string, unknown> | null>(null);
  const [investigationOpen, setInvestigationOpen] = useState(false);
  const surfaceCommandRef = useRef<
    ((cmd: Record<string, unknown>) => void) | null
  >(null);

  const {
    initialSnapshot,
    graphs,
    workspaceId,
    workspaceName,
    setWorkspaceName,
    activePaneIndex,
    setActivePaneIndex,
    handlePaneHandle,
    dispatchPerPane,
    commitGraphs,
    clearPendingCommands,
    handleSourceChangeAt,
    handleAddGraph,
    handleCloseAt,
    captureSnapshot,
    situation,
    situationDismissed,
    commitSituation,
    commitSituationDismissed,
    isOwnSavedSettings,
  } = useNetworkWorkspaceSync({
    initialData: restoredSnapshot ?? initialData,
    projectId,
    pushSnapshot,
    contextRef,
  });

  useNetworkWorkspaceRealtime({
    projectId,
    workspaceId,
    onSnapshot: setRestoredSnapshot,
    isOwnSavedSettings,
  });

  const canPublish = Boolean(
    workspaceId && projectId && entitlements.has("publication.create"),
  );
  const showPublish = entitlements.has("publication.create");
  const publishDisabledReason = !workspaceId
    ? i18nT("Open this network from a saved workspace to publish it")
    : !projectId
      ? i18nT("No project selected")
      : null;

  useNetworkWorkspaceCommandDispatch({
    commandRef,
    surfaceCommandRef,
    commitGraphs,
    dispatchPerPane,
    clearPendingCommands,
    graphs,
    activePaneIndex,
    setActivePaneIndex,
    canPublish,
    publishDisabledReason,
    workspaceId,
    setPublishOpen,
    setCitationOpen,
    commitSituation,
    setInvestigationOpen,
  });

  const headerLeading = workspaceId ? (
    <NetworkWorkspaceHeader
      workspaceId={workspaceId}
      workspaceName={workspaceName}
      citationOpen={citationOpen}
      onCitationOpenChange={setCitationOpen}
      canPublish={canPublish}
      showPublish={showPublish}
      publishDisabledReason={publishDisabledReason}
      onPublishClick={() => setPublishOpen(true)}
      captureSnapshot={captureSnapshot}
      onRestoreSnapshot={setRestoredSnapshot}
      onWorkspaceRenamed={setWorkspaceName}
      situation={situation}
      onSituationChange={commitSituation}
      investigationOpen={investigationOpen}
      onInvestigationOpenChange={setInvestigationOpen}
      canEdit={canEdit}
    />
  ) : undefined;

  return (
    <div className="relative h-full min-h-0">
      <NetworkSurface
        graphs={graphs}
        onSourceChangeAt={handleSourceChangeAt}
        onCloseAt={handleCloseAt}
        onAddGraph={handleAddGraph}
        headerLeading={headerLeading}
        showEmptyStateCtas={false}
        onPaneHandle={handlePaneHandle}
        activePaneIndex={activePaneIndex}
        onActivePaneChange={setActivePaneIndex}
        initialPaneStates={initialSnapshot.pane_states}
        surfaceCommandRef={surfaceCommandRef}
      />
      {situation && !situationDismissed ? (
        <SituationStrip
          situation={situation}
          onOpen={() => setInvestigationOpen(true)}
          onDismiss={() => commitSituationDismissed(true)}
        />
      ) : null}
      {canPublish && workspaceId && projectId && (
        <PublishDialog
          open={publishOpen}
          onOpenChange={setPublishOpen}
          projectId={projectId}
          sourceType="network"
          sourceId={workspaceId}
          sourceName={workspaceName ?? "Network workspace"}
        />
      )}
    </div>
  );
}
