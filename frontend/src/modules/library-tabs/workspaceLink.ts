import type { WorkspaceKind } from "@/hooks/useWorkspaceTabs";
import { getWorkspaceRegistry } from "@/hooks/workspaceRegistry";
import { workspaceKindFromUrl } from "@/modules/research-agent/ResearchViewModel";
export function workspaceLink(
  url: URL,
  projectId: string,
): { kind: WorkspaceKind; id: string; data?: Record<string, unknown> } | null {
  if (
    url.origin !== window.location.origin ||
    !url.pathname.startsWith(`/projects/${projectId}/`)
  )
    return null;
  const path = url.pathname.slice(`/projects/${projectId}/`.length);
  if (path === "research") {
    const kind = workspaceKindFromUrl(url.searchParams.get("workspace_kind"));
    const id = url.searchParams.get("workspace_id");
    return kind && id
      ? {
          kind,
          id,
          data:
            kind === "model_studio"
              ? {
                  workspace_id: id,
                  selected_model_id: url.searchParams.get("model"),
                  active_section: url.searchParams.get("tab"),
                  creating: url.searchParams.get("new") === "1",
                }
              : undefined,
        }
      : null;
  }
  const generic = path.match(/^workspaces\/([^/]+)\/([^/]+)\/standalone$/);
  if (
    generic &&
    getWorkspaceRegistry().some((entry) => entry.type === generic[1])
  )
    return { kind: generic[1] as WorkspaceKind, id: generic[2] };
  const editor = path.match(
    /^(document-workspaces|transforms)\/([^/]+)\/edit$/,
  );
  if (editor)
    return {
      kind: editor[1] === "transforms" ? "transform" : "document_workspace",
      id: editor[2],
    };
  const publication = path.match(/^publications\/([^/]+)\/standalone$/);
  return publication ? { kind: "publication", id: publication[1] } : null;
}
