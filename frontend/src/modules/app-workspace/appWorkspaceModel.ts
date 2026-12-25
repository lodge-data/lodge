import { defineText } from "@/lib/i18n";
import type {
  AppBuildState,
  AppWorkbenchView,
  AppWorkspaceRead,
} from "./types";
import type { AppRuntimeContext } from "./appRuntimeContext";

export const DIRTY_APP_RELOAD_MESSAGE =
  defineText("This app has unsaved edits. Save them or explicitly discard them before reloading.");

export function confirmAppReload(
  dirty: boolean,
  confirmDiscard: () => boolean,
): boolean {
  return !dirty || confirmDiscard();
}

export type AppPreviewStatus =
  "not_run" | "building" | "starting" | "ready" | "error";

export function appAgentContext({
  workspaceId,
  projectId,
  selectedPath,
  view,
  dirty,
  buildStatus,
  previewStatus,
  previewErrorCount,
  editorSessionActive = false,
  runtimeContext = {},
}: {
  workspaceId: string | null;
  projectId: string | null;
  selectedPath: string | null;
  view: AppWorkbenchView;
  dirty: boolean;
  buildStatus: AppBuildState["status"];
  previewStatus: AppPreviewStatus;
  previewErrorCount: number;
  editorSessionActive?: boolean;
  runtimeContext?: AppRuntimeContext;
}): Record<string, unknown> {
  return {
    type: "app",
    workspace_id: workspaceId,
    project_id: projectId,
    active_file: selectedPath,
    view,
    dirty,
    editor_session_active: editorSessionActive,
    build_status: buildStatus,
    build_error_count: buildStatus === "error" ? 1 : 0,
    preview_status: previewStatus,
    preview_error_count: previewErrorCount,
    app_context: runtimeContext,
  };
}

export function workspaceIdFrom(
  initialData?: Record<string, unknown> | null,
): string | null {
  const id = initialData?.workspace_id ?? initialData?.workspaceId;
  return typeof id === "string" && id.length > 0 ? id : null;
}

export function firstSourcePath(workspace: AppWorkspaceRead): string | null {
  const paths = Object.keys(workspace.source_files).sort();
  return paths.find((path) => path === "src/App.tsx") ?? paths[0] ?? null;
}
