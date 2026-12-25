import { useAuth } from "@/providers/AuthProvider";
import { useProjectBranch } from "@/modules/branches/ProjectBranchContext";

/** The identity a tab set's restored pages belong to: one person, project,
 *  branch, and conversation. The tab set keys its state by it, and the
 *  workbench reads the same storage before the tab set mounts. */
export function useAssetTabsScope(
  projectId: string | null | undefined,
  conversationId: string | null | undefined,
) {
  const { user } = useAuth();
  const { activeEnvironment } = useProjectBranch();
  const scope = `${user?.tenant_id}.${user?.user_id}.${projectId}.${activeEnvironment?.id ?? "main"}.${conversationId ?? "new"}`;
  return { scope, storageKey: `lodge.asset-tabs.${scope}` };
}
