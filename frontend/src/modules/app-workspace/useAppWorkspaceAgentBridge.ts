import {
  useEffect,
  type Dispatch,
  type MutableRefObject,
  type SetStateAction,
} from "react";
import type { WorkspaceCommandHandler } from "@/modules/research-agent/workspaceCommandTypes";
import type { WorkspaceCommandResult } from "@/modules/research-agent/workspaceCommandTypes";
import type { AppPreviewStep } from "./appPreviewProtocol";
import type { AppRuntimeContext } from "./appRuntimeContext";
import { appAgentContext, type AppPreviewStatus } from "./appWorkspaceModel";
import type { AppBuildState, AppWorkbenchView } from "./types";
import type { RunAppPreview } from "./useAppPreviewRunRequests";
import { defineSourceText } from "@/lib/i18n";

interface AppWorkspaceAgentBridgeOptions {
  workspaceId: string | null;
  projectId: string | null;
  workspaceAvailable: boolean;
  view: AppWorkbenchView;
  buildStatus: AppBuildState["status"];
  previewStatus: AppPreviewStatus;
  previewErrorCount: number;
  runtimeContext: AppRuntimeContext;
  editorSessionActive: boolean;
  reload: () => boolean;
  run: RunAppPreview;
  reloadBlockedMessage: string;
  setView: Dispatch<SetStateAction<AppWorkbenchView>>;
  commandRef?: MutableRefObject<WorkspaceCommandHandler | null>;
  contextRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  refreshRef?: MutableRefObject<(() => void) | null>;
  pushSnapshot?: (data: Record<string, unknown>) => void;
}

interface DispatchAppWorkspaceCommandOptions {
  command: Record<string, unknown>;
  workspaceId: string | null;
  reload: () => boolean;
  reloadBlockedMessage: string;
  run: RunAppPreview;
  setView: Dispatch<SetStateAction<AppWorkbenchView>>;
}

export async function dispatchAppWorkspaceCommand({
  command,
  workspaceId,
  reload,
  reloadBlockedMessage,
  run,
  setView,
}: DispatchAppWorkspaceCommandOptions): Promise<WorkspaceCommandResult> {
  if (
    command.run === true &&
    typeof command.workspace_id === "string" &&
    command.workspace_id !== workspaceId
  ) {
    return {
      ok: false,
      message: defineSourceText(
        "The preview command targets a different app workspace.",
      ),
    };
  }
  if (
    command.refresh === true ||
    command.reload === true ||
    command.action === "reload"
  ) {
    if (!reload()) return { ok: false, message: reloadBlockedMessage };
  }
  if (command.view === "code" || command.view === "preview") {
    setView(command.view);
  }
  if (typeof command.file_path === "string") setView("code");
  if (command.run === true) {
    if (
      typeof command.workspace_revision !== "number" ||
      !Number.isSafeInteger(command.workspace_revision) ||
      command.workspace_revision < 1
    ) {
      return {
        ok: false,
        message: defineSourceText(
          "The preview command is missing its saved workspace revision.",
        ),
      };
    }
    setView("preview");
    return run(
      command.workspace_revision,
      Array.isArray(command.steps) ? (command.steps as AppPreviewStep[]) : [],
    );
  }
  return { ok: true };
}

export function useAppWorkspaceAgentBridge({
  workspaceId,
  projectId,
  workspaceAvailable,
  view,
  buildStatus,
  previewStatus,
  previewErrorCount,
  runtimeContext,
  editorSessionActive,
  reload,
  run,
  reloadBlockedMessage,
  setView,
  commandRef,
  contextRef,
  refreshRef,
  pushSnapshot,
}: AppWorkspaceAgentBridgeOptions): void {
  useEffect(() => {
    if (!workspaceAvailable || !pushSnapshot) return;
    pushSnapshot({ workspace_id: workspaceId, view });
  }, [pushSnapshot, view, workspaceAvailable, workspaceId]);

  useEffect(() => {
    if (!refreshRef) return;
    refreshRef.current = reload;
    return () => {
      refreshRef.current = null;
    };
  }, [refreshRef, reload]);

  useEffect(() => {
    if (!contextRef) return;
    contextRef.current = () =>
      appAgentContext({
        workspaceId,
        projectId,
        selectedPath: null,
        view,
        dirty: false,
        editorSessionActive,
        buildStatus,
        previewStatus,
        previewErrorCount,
        runtimeContext,
      });
    return () => {
      contextRef.current = null;
    };
  }, [
    buildStatus,
    contextRef,
    editorSessionActive,
    previewErrorCount,
    previewStatus,
    projectId,
    runtimeContext,
    view,
    workspaceId,
  ]);

  useEffect(() => {
    if (!commandRef) return;
    commandRef.current = (command) =>
      dispatchAppWorkspaceCommand({
        command,
        workspaceId,
        reload,
        reloadBlockedMessage,
        run,
        setView,
      });
    return () => {
      commandRef.current = null;
    };
  }, [commandRef, reload, reloadBlockedMessage, run, setView, workspaceId]);
}
