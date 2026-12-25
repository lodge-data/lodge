import type { WorkspaceKind, WorkspaceType } from "@/hooks/useWorkspaceTabs";

const URL_WORKSPACE_KINDS = new Set<WorkspaceKind>([
  "document",
  "document_workspace",
  "network",
  "transform",
  "spreadsheet",
  "publication",
  "workflow_automation",
  "ontology",
  "app",
  "model_studio",
  "video",
]);

export function workspaceKindFromUrl(
  value: string | null,
): WorkspaceKind | null {
  return value && URL_WORKSPACE_KINDS.has(value as WorkspaceKind)
    ? (value as WorkspaceKind)
    : null;
}
export function typeToKind(
  type: Exclude<WorkspaceType, null>,
): WorkspaceKind | null {
  return type;
}

export function extractWorkspaceId(
  type: Exclude<WorkspaceType, null>,
  data: Record<string, unknown>,
): string | null {
  const pick = (...keys: string[]): string | null => {
    for (const key of keys) {
      const value = data[key];
      if (typeof value === "string" && value) return value;
    }
    return null;
  };
  switch (type) {
    case "network":
      return pick("workspace_id", "networkWorkspaceId");
    case "document_workspace":
    case "spreadsheet":
    case "ontology":
    case "app":
    case "model_studio":
    case "video":
      return pick("workspace_id", "workspaceId");
    case "transform":
      return pick("transform_id", "transformId", "workspace_id");
    case "workflow_automation":
      return pick(
        "workflow_id",
        "definition_id",
        "workspace_id",
        "workspaceId",
      );
  }
}
