import { lazy, Suspense, type ReactNode } from "react";
import type { WorkspaceType } from "@/hooks/useWorkspaceTabs";
import { OntologyStudioLoadingSkeleton } from "@/modules/ontology-studio/OntologyStudioLoadingSkeleton";
import { AppWorkspaceLoadingSkeleton } from "@/modules/app-workspace/AppWorkspaceSkeletons";
import { SpreadsheetWorkspaceSkeleton } from "@/modules/spreadsheet/SpreadsheetWorkspaceSkeleton";
import type {
  WorkspaceRenderer as WorkspaceRendererFn,
  WorkspaceRendererArgs,
} from "./workspaceRendererTypes";
import { useI18n } from "@/lib/i18n";

const SpreadsheetWorkspace = lazy(() =>
  import("@/modules/spreadsheet/SpreadsheetWorkspace").then((module) => ({
    default: module.SpreadsheetWorkspace,
  })),
);
const DocumentWorkspace = lazy(() =>
  import("./workspaces/DocumentWorkspace").then((module) => ({
    default: module.DocumentWorkspace,
  })),
);
const NetworkWorkspace = lazy(() =>
  import("./workspaces/NetworkWorkspace").then((module) => ({
    default: module.NetworkWorkspace,
  })),
);
const TransformWorkspace = lazy(() =>
  import("./workspaces/TransformWorkspace").then((module) => ({
    default: module.TransformWorkspace,
  })),
);
const WorkflowAutomationWorkspace = lazy(() =>
  import("./workspaces/WorkflowAutomationWorkspace").then((module) => ({
    default: module.WorkflowAutomationWorkspace,
  })),
);
const OntologyStudioWorkspace = lazy(() =>
  import("./workspaces/OntologyStudioWorkspace").then((module) => ({
    default: module.OntologyStudioWorkspace,
  })),
);
const AppWorkspace = lazy(() =>
  import("@/modules/app-workspace/AppWorkspace").then((module) => ({
    default: module.AppWorkspace,
  })),
);
const ModelStudioWorkspace = lazy(() =>
  import("@/modules/models/ModelStudioWorkspace").then((module) => ({
    default: module.ModelStudioWorkspace,
  })),
);
const VideoWorkspace = lazy(() =>
  import("@/modules/video/VideoWorkspace").then((module) => ({
    default: module.VideoWorkspace,
  })),
);
type StandaloneWorkspaceType = Exclude<WorkspaceType, null>;

/**
 * Kind-specific fallbacks while a workspace's code chunk downloads.
 *
 * Parallel to {@link WORKSPACE_RENDERERS}: a kind that has a skeleton worth
 * showing registers it here, and everything else falls back to the generic
 * line. These components must live outside the lazy chunks -- a fallback
 * cannot be loaded from the bundle it is waiting for.
 */
const WORKSPACE_LOADING_FALLBACKS: Partial<
  Record<StandaloneWorkspaceType, () => ReactNode>
> = {
  ontology: () => <OntologyStudioLoadingSkeleton />,
  app: () => <AppWorkspaceLoadingSkeleton />,
  spreadsheet: () => <SpreadsheetWorkspaceSkeleton />,
};

function WorkspaceRendererLoading({ type }: { type: StandaloneWorkspaceType }) {
  const { t: i18nT } = useI18n();
  const fallback = WORKSPACE_LOADING_FALLBACKS[type];
  if (fallback) return fallback();
  return (
    <div className="text-muted-foreground flex h-full items-center justify-center text-sm">
      {i18nT("Loading workspace...")}
    </div>
  );
}

export function StandaloneWorkspaceRenderer({
  type,
  workspaceData,
  commandRef,
  contextRef,
  refreshRef,
  pushSnapshot,
}: WorkspaceRendererArgs & { type: StandaloneWorkspaceType }): ReactNode {
  return (
    <WorkspaceRenderer
      type={type}
      workspaceData={workspaceData}
      commandRef={commandRef}
      contextRef={contextRef}
      refreshRef={refreshRef}
      pushSnapshot={pushSnapshot}
      standalone
    />
  );
}

export function WorkspaceRenderer({
  type,
  workspaceData,
  commandRef,
  contextRef,
  refreshRef,
  pushSnapshot,
  conversationId,
  standalone,
  activeWork,
}: WorkspaceRendererArgs & { type: StandaloneWorkspaceType }): ReactNode {
  return (
    <Suspense fallback={<WorkspaceRendererLoading type={type} />}>
      {WORKSPACE_RENDERERS[type]({
        workspaceData,
        commandRef,
        contextRef,
        refreshRef,
        pushSnapshot,
        conversationId,
        standalone,
        activeWork,
      })}
    </Suspense>
  );
}

const WORKSPACE_RENDERERS: Record<
  StandaloneWorkspaceType,
  WorkspaceRendererFn
> = {
  network: ({ workspaceData, commandRef, contextRef, pushSnapshot }) => (
    <NetworkWorkspace
      initialData={workspaceData}
      commandRef={commandRef}
      contextRef={contextRef}
      pushSnapshot={pushSnapshot}
    />
  ),
  document_workspace: ({
    workspaceData,
    commandRef,
    contextRef,
    pushSnapshot,
  }) => (
    <DocumentWorkspace
      initialData={workspaceData}
      commandRef={commandRef}
      contextRef={contextRef}
      pushSnapshot={pushSnapshot}
    />
  ),
  transform: ({ workspaceData, commandRef }) => (
    <TransformWorkspace initialData={workspaceData} commandRef={commandRef} />
  ),
  workflow_automation: ({
    workspaceData,
    commandRef,
    contextRef,
    refreshRef,
    pushSnapshot,
    conversationId,
  }) => (
    <WorkflowAutomationWorkspace
      initialData={workspaceData}
      commandRef={commandRef}
      contextRef={contextRef}
      refreshRef={refreshRef}
      pushSnapshot={pushSnapshot}
      conversationId={conversationId}
    />
  ),
  spreadsheet: ({ workspaceData, commandRef, contextRef, pushSnapshot }) => (
    <SpreadsheetWorkspace
      initialData={workspaceData}
      commandRef={commandRef}
      contextRef={contextRef}
      pushSnapshot={pushSnapshot}
    />
  ),
  ontology: ({
    workspaceData,
    commandRef,
    contextRef,
    refreshRef,
    pushSnapshot,
    conversationId,
    activeWork,
  }) => (
    <OntologyStudioWorkspace
      initialData={workspaceData}
      commandRef={commandRef}
      contextRef={contextRef}
      refreshRef={refreshRef}
      pushSnapshot={pushSnapshot}
      conversationId={conversationId}
      activeWork={activeWork}
    />
  ),
  app: ({
    workspaceData,
    commandRef,
    contextRef,
    refreshRef,
    pushSnapshot,
  }) => (
    <AppWorkspace
      initialData={workspaceData}
      commandRef={commandRef}
      contextRef={contextRef}
      refreshRef={refreshRef}
      pushSnapshot={pushSnapshot}
    />
  ),
  model_studio: ({ workspaceData, contextRef, pushSnapshot }) => (
    <ModelStudioWorkspace
      workspaceData={workspaceData}
      contextRef={contextRef}
      pushSnapshot={pushSnapshot}
    />
  ),
  video: ({ workspaceData, commandRef, contextRef, pushSnapshot }) => (
    <VideoWorkspace
      initialData={workspaceData}
      commandRef={commandRef}
      contextRef={contextRef}
      pushSnapshot={pushSnapshot}
    />
  ),
};
