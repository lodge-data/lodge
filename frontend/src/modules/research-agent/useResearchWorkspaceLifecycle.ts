import { useEffect, useRef, useState, type RefObject } from "react";
import { toast } from "sonner";
import type { ChatMessage } from "@/hooks/useResearchStream";
import {
  stableStringify,
  type TabState,
  type WorkspaceKind,
  type WorkspaceTabsServerState,
} from "@/hooks/useWorkspaceTabs";
import {
  createWorkspaceSnapshot,
  listWorkspaceSnapshots,
} from "@/modules/snapshots/api";
import { hasApiStatus } from "@/api/client";
import { getViewAs } from "@/api/viewAs";
import {
  isTabToolName,
  isTabToolResultPayload,
  previewedAppId,
} from "./tabToolGuards";
import type { WorkspaceTabRefs } from "./WorkspacePanel";
import { useI18n } from "@/lib/i18n";

interface WorkspaceLifecycleArgs {
  conversationId: string | null;
  urlConversationId: string | null;
  urlWorkspaceKind: WorkspaceKind | null;
  urlWorkspaceId: string | null;
  urlWorkspaceData?: Record<string, unknown>;
  initialWorkspaceDataByKeyRef: RefObject<Map<string, Record<string, unknown>>>;
  tabs: TabState[];
  activeTab: TabState | null;
  activeTabId: string | null;
  messages: ChatMessage[];
  openTab: (args: {
    workspaceKind: WorkspaceKind;
    workspaceId: string;
    setActive: boolean;
    initialData?: Record<string, unknown>;
  }) => Promise<void>;
  pushSnapshot: (tabId: string, state: Record<string, unknown>) => void;
  hydrateFromServer: (state: WorkspaceTabsServerState) => void;
}

export function useResearchWorkspaceLifecycle({
  conversationId,
  urlConversationId,
  urlWorkspaceKind,
  urlWorkspaceId,
  urlWorkspaceData,
  initialWorkspaceDataByKeyRef,
  tabs,
  activeTab,
  activeTabId,
  messages,
  openTab,
  pushSnapshot,
  hydrateFromServer,
}: WorkspaceLifecycleArgs) {
  const { t: i18nT } = useI18n();
  const [storedRefsByTabId] = useState(
    () => new Map<string, WorkspaceTabRefs>(),
  );
  const refsByTabId = syncTabRefsInPlace(storedRefsByTabId, tabs);
  const directUrlWorkspaceOpenRef = useRef<string | null>(null);
  const hydratedTabIdsRef = useRef<Set<string>>(new Set());
  const hydratingTabIdsRef = useRef<Set<string>>(new Set());
  const lastPostedSigByTab = useRef<Map<string, string>>(new Map());
  const pendingSigByTab = useRef<Map<string, string>>(new Map());
  const lastAppliedToolCallIdRef = useRef<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    for (const tab of tabs) {
      if (hydratedTabIdsRef.current.has(tab.tabId)) continue;
      hydratedTabIdsRef.current.add(tab.tabId);
      if (tab.workspaceKind === "document") {
        continue;
      }
      lastPostedSigByTab.current.set(
        tab.tabId,
        stableStringify(tab.workspaceData ?? {}),
      );
      hydratingTabIdsRef.current.add(tab.tabId);
      const workspaceKey = `${tab.workspaceKind}:${tab.workspaceId}`;
      void listWorkspaceSnapshots(tab.workspaceKind, tab.workspaceId, 1)
        .then((snapshots) => {
          if (cancelled) return;
          const initialData =
            initialWorkspaceDataByKeyRef.current.get(workspaceKey);
          if (initialData) {
            lastPostedSigByTab.current.set(
              tab.tabId,
              stableStringify(initialData),
            );
            pushSnapshot(tab.tabId, initialData);
            return;
          }
          if (snapshots.length === 0) return;
          const latest = snapshots[0];
          const state = latest.state as Record<string, unknown>;
          lastPostedSigByTab.current.set(tab.tabId, stableStringify(state));
          pushSnapshot(tab.tabId, state);
        })
        .catch((err: unknown) => {
          // A view-as session restores tabs as the viewed person, who may not
          // be able to open some of them: those keep their default state, and
          // the workspace itself shows that it is unavailable.
          if (getViewAs() && hasApiStatus(err, 403, 404)) return;
          toast.error(
            err instanceof Error
              ? i18nT("Workspace snapshot could not be restored: {value0}", {
                  value0: err.message,
                })
              : i18nT("Workspace snapshot could not be restored."),
          );
        })
        .finally(() => {
          initialWorkspaceDataByKeyRef.current.delete(workspaceKey);
          hydratingTabIdsRef.current.delete(tab.tabId);
        });
    }
    const live = new Set(tabs.map((tab) => tab.tabId));
    for (const id of Array.from(hydratedTabIdsRef.current)) {
      if (!live.has(id)) hydratedTabIdsRef.current.delete(id);
    }
    return () => {
      cancelled = true;
    };
  }, [initialWorkspaceDataByKeyRef, tabs, pushSnapshot, i18nT]);

  useEffect(() => {
    if (!activeTab) return;
    // Viewing as someone saves nothing: the arrow history stays on screen.
    if (getViewAs()) return;
    if (hydratingTabIdsRef.current.has(activeTab.tabId)) return;
    if (activeTab.workspaceKind === "document") {
      return;
    }
    const sig = stableStringify(activeTab.workspaceData ?? {});
    if (lastPostedSigByTab.current.get(activeTab.tabId) === sig) return;
    if (pendingSigByTab.current.get(activeTab.tabId) === sig) return;
    pendingSigByTab.current.set(activeTab.tabId, sig);
    void createWorkspaceSnapshot({
      workspace_kind: activeTab.workspaceKind,
      workspace_id: activeTab.workspaceId,
      state: (activeTab.workspaceData ?? {}) as Record<string, unknown>,
      conversation_id: conversationId ?? null,
    })
      .then(() => {
        if (pendingSigByTab.current.get(activeTab.tabId) !== sig) return;
        pendingSigByTab.current.delete(activeTab.tabId);
        lastPostedSigByTab.current.set(activeTab.tabId, sig);
      })
      .catch((err: unknown) => {
        if (pendingSigByTab.current.get(activeTab.tabId) === sig)
          pendingSigByTab.current.delete(activeTab.tabId);
        toast.error(
          err instanceof Error
            ? i18nT("Workspace snapshot was not saved: {value0}", {
                value0: err.message,
              })
            : i18nT("Workspace snapshot was not saved."),
        );
      });
  }, [activeTab, conversationId, i18nT]);

  useEffect(() => {
    const live = new Set(tabs.map((tab) => tab.tabId));
    for (const tabId of Array.from(lastPostedSigByTab.current.keys())) {
      if (!live.has(tabId)) lastPostedSigByTab.current.delete(tabId);
    }
    for (const tabId of Array.from(pendingSigByTab.current.keys())) {
      if (!live.has(tabId)) pendingSigByTab.current.delete(tabId);
    }
  }, [tabs]);

  useEffect(() => {
    if (!urlWorkspaceKind || !urlWorkspaceId) return;
    if (urlConversationId && conversationId !== urlConversationId) return;
    const key = `${conversationId ?? "new"}:${urlWorkspaceKind}:${urlWorkspaceId}`;
    if (directUrlWorkspaceOpenRef.current === key) return;
    directUrlWorkspaceOpenRef.current = key;
    const opened = tabs.find(
      (tab) =>
        tab.workspaceKind === urlWorkspaceKind &&
        tab.workspaceId === urlWorkspaceId,
    );
    if (opened?.tabId === activeTabId) {
      if (urlWorkspaceData) pushSnapshot(opened.tabId, urlWorkspaceData);
      return;
    }
    void openTab({
      workspaceKind: urlWorkspaceKind,
      workspaceId: urlWorkspaceId,
      setActive: true,
      initialData: urlWorkspaceData,
    }).catch((err) => {
      directUrlWorkspaceOpenRef.current = null;
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to open workspace"),
      );
    });
  }, [
    conversationId,
    activeTabId,
    pushSnapshot,
    i18nT,
    openTab,
    tabs,
    urlConversationId,
    urlWorkspaceData,
    urlWorkspaceId,
    urlWorkspaceKind,
  ]);

  useEffect(() => {
    const last = messages[messages.length - 1];
    if (!last || last.role !== "assistant") return;
    for (let i = last.blocks.length - 1; i >= 0; i--) {
      const block = last.blocks[i];
      if (block.type !== "tool_result") continue;
      const appId = previewedAppId(block);
      if (!appId && !isTabToolName(block.tool)) continue;
      if (block.toolCallId === lastAppliedToolCallIdRef.current) return;
      if (appId) {
        lastAppliedToolCallIdRef.current = block.toolCallId;
        const open = tabs.some(
          (tab) =>
            tab.tabId === activeTabId &&
            tab.workspaceKind === "app" &&
            tab.workspaceId === appId,
        );
        if (!open)
          void openTab({
            workspaceKind: "app",
            workspaceId: appId,
            setActive: true,
          }).catch((err: unknown) => {
            toast.error(
              err instanceof Error
                ? err.message
                : i18nT("Failed to open workspace"),
            );
          });
        return;
      }
      if (!isTabToolResultPayload(block.result)) return;
      lastAppliedToolCallIdRef.current = block.toolCallId;
      hydrateFromServer({
        tabs: block.result.tabs,
        active_tab_id: block.result.active_tab_id,
      });
      return;
    }
  }, [messages, hydrateFromServer, openTab, tabs, activeTabId, i18nT]);

  return {
    refsByTabId,
    activeRefs: activeTabId ? refsByTabId.get(activeTabId) : undefined,
    lastAppliedToolCallIdRef,
  };
}

function syncTabRefsInPlace(
  current: Map<string, WorkspaceTabRefs>,
  tabs: TabState[],
) {
  const live = new Set(tabs.map((tab) => tab.tabId));
  for (const tab of tabs) {
    if (!current.has(tab.tabId)) {
      current.set(tab.tabId, {
        commandRef: { current: null },
        contextRef: { current: null },
        refreshRef: { current: null },
      });
    }
  }
  for (const tabId of current.keys()) {
    if (!live.has(tabId)) current.delete(tabId);
  }
  return current;
}
