import { Navigate, useLocation, useParams } from "react-router-dom";
import { getWorkspaceOpenPath, getWorkspaceRegistry } from "@/hooks/workspaceRegistry";
import type { WorkspaceKind } from "@/hooks/useWorkspaceTabs";
import { useI18n } from "@/lib/i18n";

/** Existing editor links enter the same workspace tabs as every Open action. */
export function WorkspaceStandalonePage({ kind }: { kind?: WorkspaceKind }) {
  const { projectId, workspaceId, publicationId, type } = useParams();
  const location = useLocation();
  const { t } = useI18n();
  const workspaceKind = kind ?? getWorkspaceRegistry().find((entry) => entry.type === type)?.type;
  const id = workspaceId ?? publicationId;
  if (!projectId || !id || !workspaceKind) {
    return <div className="p-4 text-sm text-destructive">{t("Unknown workspace.")}</div>;
  }
  const target = getWorkspaceOpenPath(workspaceKind, projectId, id);
  const [pathname, search] = target.split("?");
  const query = new URLSearchParams(search);
  for (const [key, value] of new URLSearchParams(location.search)) {
    if (key !== "workspace_kind" && key !== "workspace_id") query.append(key, value);
  }
  return <Navigate replace to={`${pathname}${query.size ? `?${query}` : ""}${location.hash}`} />;
}
