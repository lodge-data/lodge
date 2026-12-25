import type { WorkspaceKind } from "./useWorkspaceTabs";

/** Open a workspace in the project's existing workbench. */
export function getWorkspaceOpenPath(
  kind: WorkspaceKind,
  projectId: string,
  workspaceId: string,
): string {
  const params = new URLSearchParams({
    workspace_kind: kind,
    workspace_id: workspaceId,
  });
  return `/projects/${projectId}/research?${params}`;
}
