import type { WorkspaceType } from "@/hooks/useWorkspaceTabs";

export function stripWorkspaceContext(content: string) {
  return content
    .replace(/\n\n\[Workspace context:[^\]]*\]/g, "")
    .replace(/\n\n\[Workspace context\][\s\S]*?\[\/Workspace context\]/g, "")
    .trim();
}
export function formatWorkspaceContextBlock(
  workspaceType: WorkspaceType,
  workspaceContext: Record<string, unknown> | null,
) {
  const lines = [`type: ${workspaceType}`];
  if (workspaceContext) {
    for (const [key, value] of Object.entries(workspaceContext)) {
      if (
        value == null ||
        value === "" ||
        (Array.isArray(value) && value.length === 0)
      ) {
        continue;
      }
      lines.push(
        `${key}: ${typeof value === "string" ? value : JSON.stringify(value)}`,
      );
    }
  }
  return `\n\n[Workspace context]\n${lines.join("\n")}\n[/Workspace context]`;
}
