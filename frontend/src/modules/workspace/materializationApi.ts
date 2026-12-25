import { apiFetch } from "@/api/client";
import { libraryFolderHeaders } from "@/api/libraryFolder";
import type { WorkspaceMaterializationTarget } from "./manifestApi";
import { defineSourceText } from "@/lib/i18n";

export type WorkspaceMaterializationMode = "commit_existing" | "create_asset";

export interface WorkspaceMaterializeRequest {
  target_asset_kind: string;
  target_mode?: WorkspaceMaterializationMode;
  target_asset_id?: string;
  workspace_version_id?: string;
  options?: Record<string, unknown>;
}

export interface WorkspaceMaterializeResponse {
  asset_kind: string;
  asset_id: string;
  target_mode: WorkspaceMaterializationMode;
  transaction_id: string | null;
  workspace_version_id: string | null;
  materialization_id: string | null;
  event_id: string | null;
  metadata: Record<string, unknown>;
}

export interface WorkspaceMaterializationOutcome extends WorkspaceMaterializeResponse {
  row_count?: number;
  mode?: string;
  key_columns?: string[] | null;
}

export function workspaceMaterializationPath(
  workspaceKind: string,
  workspaceId: string,
): string {
  return `/workspaces/${encodeURIComponent(workspaceKind)}/${encodeURIComponent(
    workspaceId,
  )}/materialize`;
}

export function normalizeMaterializationMode(
  mode: string,
): WorkspaceMaterializationMode {
  if (mode === "create_asset" || mode === "commit_existing") return mode;
  return "commit_existing";
}

export function defaultMaterializationTarget(
  targets: WorkspaceMaterializationTarget[],
): WorkspaceMaterializationTarget | null {
  return targets.find((target) => target.registry_materializer) ?? null;
}

export function materializationModeLabel(
  mode: WorkspaceMaterializationMode,
): string {
  return mode === "create_asset" ? defineSourceText("New asset") : defineSourceText("New commit");
}

export async function materializeWorkspace(
  workspaceKind: string,
  workspaceId: string,
  body: WorkspaceMaterializeRequest,
  folderId?: string,
): Promise<WorkspaceMaterializeResponse> {
  return apiFetch<WorkspaceMaterializeResponse>(
    workspaceMaterializationPath(workspaceKind, workspaceId),
    {
      method: "POST",
      body: JSON.stringify(body),
      headers: libraryFolderHeaders(folderId),
    },
  );
}

export async function materializeWorkspaceTarget({
  workspaceKind,
  workspaceId,
  target,
  targetMode,
  options,
  folderId,
}: {
  workspaceKind: string;
  workspaceId: string;
  target: WorkspaceMaterializationTarget;
  targetMode: WorkspaceMaterializationMode;
  options?: Record<string, unknown>;
  /** Where a newly created asset lands. */
  folderId?: string;
}): Promise<WorkspaceMaterializationOutcome> {
  if (target.registry_materializer) {
    return materializeWorkspace(
      workspaceKind,
      workspaceId,
      {
        target_asset_kind: target.asset_kind,
        target_mode: targetMode,
        options,
      },
      folderId,
    );
  }

  throw new Error(defineSourceText("{value0} materialization is not wired yet.", { value0: target.label }));
}
