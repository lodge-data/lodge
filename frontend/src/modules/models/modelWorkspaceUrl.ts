import type { ModelStudioTab } from "./modelStudioTabs";

interface ModelWorkspaceUrlOptions {
  modelId?: string | null;
  creating?: boolean;
  /** Where a model being created lands; the project root when absent. */
  folderId?: string;
  tab?: ModelStudioTab | null;
}

export function modelWorkspaceUrl(
  projectId: string,
  options: ModelWorkspaceUrlOptions = {},
): string {
  const params = new URLSearchParams({
    workspace_kind: "model_studio",
    workspace_id: projectId,
  });
  if (options.modelId) params.set("model", options.modelId);
  if (options.creating) params.set("new", "1");
  if (options.creating && options.folderId)
    params.set("new_folder", options.folderId);
  if (options.tab) params.set("tab", options.tab);
  return `/projects/${projectId}/research?${params}`;
}
