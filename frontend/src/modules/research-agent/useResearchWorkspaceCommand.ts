import { useCallback } from "react";
import { toast } from "sonner";
import { useLatest } from "@/hooks/useLatest";
import { useI18n } from "@/lib/i18n";
import type { WorkspaceTabRefs } from "./WorkspacePanel";

interface WorkspaceTabLike {
  tabId: string;
  workspaceId: string;
}

/** Dispatch agent controls to the targeted or selected workspace with a stable handler. */
export function useResearchWorkspaceCommand({
  activePage,
  activeTabId,
  activeRefs,
  tabs,
  refsByTabId,
  closeTab,
}: {
  activePage: boolean;
  activeTabId: string | null;
  activeRefs: WorkspaceTabRefs | undefined;
  tabs?: readonly WorkspaceTabLike[];
  refsByTabId?: ReadonlyMap<string, WorkspaceTabRefs>;
  closeTab: (tabId: string) => Promise<void>;
}) {
  const { t } = useI18n();
  const latest = useLatest(async (command: Record<string, unknown>) => {
    const targetWorkspaceId =
      typeof command.workspace_id === "string" && command.workspace_id.trim()
        ? command.workspace_id.trim()
        : null;

    if (targetWorkspaceId) {
      const targetTab = tabs?.find(
        (tab) => tab.workspaceId === targetWorkspaceId,
      );
      if (command.close) {
        if (targetTab) await closeTab(targetTab.tabId);
        return;
      }
      const targetDispatch = targetTab
        ? refsByTabId?.get(targetTab.tabId)?.commandRef.current
        : undefined;
      if (targetDispatch) {
        const result = await Promise.resolve(targetDispatch(command));
        if (result && result.ok === false) {
          toast.error(t(result.message ?? "Workspace command failed"));
        }
        return;
      }
      // A background workspace update arrived while the operator is on Library /
      // Data Map (or before the targeted workspace tab mounted). The server
      // already persisted the update, so stay quiet instead of interrupting
      // the operator with a spurious error toast.
      if (activePage || tabs) {
        return;
      }
    }

    if (activePage) {
      toast.error(t("Select a workspace tab to use workspace controls"));
      return;
    }
    if (command.close) {
      if (activeTabId) await closeTab(activeTabId);
      return;
    }
    const dispatch = activeRefs?.commandRef.current;
    if (!dispatch) {
      toast.error(t("No active workspace can handle that command"));
      return;
    }
    const result = await Promise.resolve(dispatch(command));
    if (result && result.ok === false)
      toast.error(t(result.message ?? "Workspace command failed"));
  });
  return useCallback(
    (command: Record<string, unknown>) => latest.current(command),
    [latest],
  );
}
