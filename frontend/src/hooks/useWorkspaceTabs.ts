/**
 * Multi-tab workspace state.
 *
 * Replaces the single-snapshot ``useWorkspaceState`` from the
 * pre-tabs era. Each tab carries its own arrow history; the active
 * tab pointer is the single source of truth for "which workspace is
 * the agent's per-kind control_* tools targeting." Mutations
 * (open / close / setActive / reorder) go through ``changeTabs``
 * (see ``workspaceTabTransport``); arrow
 * navigation and snapshot pushes are local-only — the snapshot table
 * is keyed by ``(workspace_kind, workspace_id)`` and shared across
 * any conversation that touches the workspace, so per-tab history
 * lives client-side.
 */

import { useCallback, useLayoutEffect, useMemo, useRef, useState } from "react";

import { createActiveTabSwitcher } from "./activeTabSwitcher";
import { changeTabs } from "./workspaceTabTransport";

export type WorkspaceType =
  | "network"
  | "document_workspace"
  | "transform"
  | "spreadsheet"
  | "workflow_automation"
  | "ontology"
  | "app"
  | "model_studio"
  | "video"
  | null;

export type WorkspaceKind =
  | "document"
  | "document_workspace"
  | "network"
  | "transform"
  | "spreadsheet"
  | "publication"
  | "workflow_automation"
  | "ontology"
  | "app"
  | "model_studio"
  | "video";

export interface WorkspaceSnapshot {
  workspaceType: Exclude<WorkspaceType, null>;
  workspaceData: Record<string, unknown> | null;
}

export interface TabState {
  tabId: string;
  position: number;
  workspaceKind: WorkspaceKind;
  workspaceType: Exclude<WorkspaceType, null>;
  workspaceId: string;
  /** The workspace's own name, as the user named it. Null when the
   * kind has no name column or the row's name is blank — the tab strip
   * falls back to the workspace-kind label. */
  workspaceName: string | null;
  workspaceData: Record<string, unknown> | null;
  history: WorkspaceSnapshot[];
  historyIndex: number;
}

export interface WorkspaceTabsServerTab {
  id: string;
  conversation_id: string;
  position: number;
  workspace_kind: WorkspaceKind;
  workspace_id: string;
  workspace_name?: string | null;
  opened_at: string;
  is_active: boolean;
}

export interface WorkspaceTabsServerState {
  tabs: WorkspaceTabsServerTab[];
  active_tab_id: string | null;
}

export interface CompactedWorkspaceHistory {
  history: WorkspaceSnapshot[];
  historyIndex: number;
}

/** Key-order-insensitive JSON.stringify for snapshot equality.
 *
 * Snapshots enter history from two sources with different key orders:
 * inline hydration deserialises server JSONB whose column order is
 * whatever the backend/serializer chose, while poll/commit pushes
 * build the object literal fresh in this file. A plain JSON.stringify
 * compare reported "different" on re-pushes of the same state, and
 * commitSnapshot's truncate-and-append path wiped the forward-arrow
 * history every time a user stepped back. Sort keys at every object
 * level so equality is structural. */
export function stableStringify(value: unknown): string {
  return JSON.stringify(value, (_, v) => {
    if (
      v &&
      typeof v === "object" &&
      !Array.isArray(v) &&
      !(v instanceof Date)
    ) {
      const sorted: Record<string, unknown> = {};
      for (const k of Object.keys(v).sort()) {
        sorted[k] = (v as Record<string, unknown>)[k];
      }
      return sorted;
    }
    return v;
  });
}

function snapshotsEqual(
  left: WorkspaceSnapshot,
  right: WorkspaceSnapshot,
): boolean {
  return (
    left.workspaceType === right.workspaceType &&
    stableStringify(left.workspaceData ?? null) ===
      stableStringify(right.workspaceData ?? null)
  );
}

export function compactWorkspaceHistory(
  history: WorkspaceSnapshot[],
  historyIndex: number,
): CompactedWorkspaceHistory {
  if (history.length === 0) {
    return { history: [], historyIndex: -1 };
  }
  const clampedIndex = Math.max(-1, Math.min(historyIndex, history.length - 1));
  const compacted: WorkspaceSnapshot[] = [];
  let nextIndex = clampedIndex;
  history.forEach((snapshot, index) => {
    const previous = compacted[compacted.length - 1];
    if (!previous || !snapshotsEqual(previous, snapshot)) {
      compacted.push(snapshot);
    }
    if (index === clampedIndex) {
      nextIndex = compacted.length - 1;
    }
  });
  return {
    history: compacted,
    historyIndex: compacted.length === 0 ? -1 : nextIndex,
  };
}

/** Translate a server kind to the agent-facing workspace_type literal. */
function kindToType(kind: WorkspaceKind): Exclude<WorkspaceType, null> {
  if (kind === "document") return "document_workspace";
  // ``publication`` doesn't have a dedicated frontend renderer; it
  // surfaces inside the ``network`` pane as a
  // read-only mode. Default to ``network`` so the renderer dispatcher
  // doesn't see an unknown literal — the ``initialData.kind = 'publication'``
  // payload tells the component to render publication mode.
  if (kind === "publication") return "network";
  return kind as Exclude<WorkspaceType, null>;
}

/** Per-kind ``initialData`` shape each renderer expects.
 *
 * Network / document / spreadsheet / operations / transform renderers read
 * ``initialData.workspace_id``. A fresh tab has no history snapshot
 * yet, so we seed ``workspaceData`` with the identity payload each
 * renderer's prop contract requires; subsequent ``pushSnapshot`` calls
 * overwrite this with the renderer's full state. */
function defaultWorkspaceData(
  kind: WorkspaceKind,
  workspaceId: string,
): Record<string, unknown> {
  if (kind === "publication")
    return { kind: "publication", publication_id: workspaceId };
  return { workspace_id: workspaceId };
}

/** Build a ``TabState`` from a server row, preserving prior history.
 *
 * On hydration / SSE re-sync, tabs the client already had keep their
 * arrow history; new tabs start with the renderer's identity payload
 * as their initial ``workspaceData`` so the renderer can mount with a
 * usable workspace_id instead of its empty state. */
function tabStateFromServer(
  serverTab: WorkspaceTabsServerTab,
  prior: TabState | undefined,
): TabState {
  const workspaceType = kindToType(serverTab.workspace_kind);
  if (prior && prior.tabId === serverTab.id) {
    // Existing tab — keep history, just sync position + active flag.
    // A rename arrives on this round-trip; a payload with no name (a
    // kind that declares no name column) keeps what we already had
    // rather than blanking the tab.
    return {
      ...prior,
      position: serverTab.position,
      workspaceKind: serverTab.workspace_kind,
      workspaceType,
      workspaceId: serverTab.workspace_id,
      workspaceName: serverTab.workspace_name ?? prior.workspaceName,
    };
  }
  return {
    tabId: serverTab.id,
    position: serverTab.position,
    workspaceKind: serverTab.workspace_kind,
    workspaceType,
    workspaceId: serverTab.workspace_id,
    workspaceName: serverTab.workspace_name ?? null,
    workspaceData: defaultWorkspaceData(
      serverTab.workspace_kind,
      serverTab.workspace_id,
    ),
    history: [],
    historyIndex: -1,
  };
}

interface OpenTabRequest {
  workspaceKind: WorkspaceKind;
  workspaceId: string;
  setActive?: boolean;
  position?: number;
}

export interface UseWorkspaceTabs {
  tabs: TabState[];
  activeTabId: string | null;
  activeTab: TabState | null;
  openTab: (req: OpenTabRequest) => Promise<void>;
  closeTab: (tabId: string) => Promise<void>;
  setActiveTab: (tabId: string) => Promise<void>;
  reorder: (orderedTabIds: string[]) => Promise<void>;
  pushSnapshot: (tabId: string, data: Record<string, unknown>) => void;
  goBack: (tabId: string) => void;
  goForward: (tabId: string) => void;
  canGoBack: (tabId: string) => boolean;
  canGoForward: (tabId: string) => boolean;
  hydrateFromServer: (state: WorkspaceTabsServerState) => void;
  resetForConversationSwitch: () => void;
}

/** Hook backing the tabbed workspace pane.
 *
 * ``conversationId`` switches the API target. When null (no
 * conversation selected yet), the server-mutating actions reject so
 * UI code never silently drops a click; arrow navigation and
 * snapshot pushes still work locally. */
export function useWorkspaceTabs(
  conversationId: string | null,
): UseWorkspaceTabs {
  const [tabs, setTabs] = useState<TabState[]>([]);
  const [activeTabId, setActiveTabIdState] = useState<string | null>(null);

  const tabsRef = useRef<TabState[]>(tabs);
  const activeRef = useRef<string | null>(activeTabId);
  // Mirror the conversation prop into a ref so the server-mutating
  // callbacks below can dereference the latest value at call time
  // rather than the closure-captured one. A parent that schedules
  // ``setConversationId`` and synchronously invokes (say) ``openTab``
  // before the next render would otherwise hit the previous prop
  // value and throw "No conversation selected" -- that's silently
  // swallowed upstream and was the original "open from artifact does
  // nothing" bug. Code paths that need the new id IMMEDIATELY (before
  // re-render) -- e.g. ``ResearchView.loadConversation`` materialising
  // a seed tab right after ``setConversationId`` -- still bypass these
  // callbacks and POST directly with an explicit convId, since the
  // ref only updates after the prop change commits.
  const conversationIdRef = useRef<string | null>(conversationId);
  useLayoutEffect(() => {
    tabsRef.current = tabs;
  }, [tabs]);
  useLayoutEffect(() => {
    activeRef.current = activeTabId;
  }, [activeTabId]);
  useLayoutEffect(() => {
    conversationIdRef.current = conversationId;
  }, [conversationId]);

  const hydrateFromServer = useCallback((state: WorkspaceTabsServerState) => {
    setTabs((prev) => {
      const priorById = new Map(prev.map((t) => [t.tabId, t]));
      const ordered = [...state.tabs].sort((a, b) => a.position - b.position);
      return ordered.map((server) =>
        tabStateFromServer(server, priorById.get(server.id)),
      );
    });
    setActiveTabIdState(state.active_tab_id);
  }, []);

  // The callback bodies below read ``conversationIdRef.current`` rather
  // than closing over the prop, so ``conversationId`` is intentionally
  // NOT in their dep arrays -- callback identity stays stable across
  // conversation switches.

  const openTab = useCallback(
    async (req: OpenTabRequest) => {
      hydrateFromServer(
        await changeTabs(conversationIdRef.current, {
          op: "open",
          workspaceKind: req.workspaceKind,
          workspaceId: req.workspaceId,
          setActive: req.setActive ?? true,
          position: req.position,
        }),
      );
    },
    [hydrateFromServer],
  );

  const closeTab = useCallback(
    async (tabId: string) => {
      hydrateFromServer(
        await changeTabs(conversationIdRef.current, { op: "close", tabId }),
      );
    },
    [hydrateFromServer],
  );

  const [switchActiveTab] = useState(() =>
    createActiveTabSwitcher({
      getActive: () => activeRef.current,
      setActive: (tabId) => {
        activeRef.current = tabId;
        setActiveTabIdState(tabId);
      },
      hydrate: (state) => hydrateFromServer(state),
    }),
  );
  const setActiveTab = useCallback(
    async (tabId: string) => {
      const convId = conversationIdRef.current;
      await switchActiveTab(tabId, () =>
        changeTabs(convId, { op: "activate", tabId }),
      );
    },
    [switchActiveTab],
  );

  const reorder = useCallback(
    async (orderedTabIds: string[]) => {
      const convId = conversationIdRef.current;
      const previousTabs = tabsRef.current;
      let appliedOptimisticReorder = false;
      const byId = new Map(previousTabs.map((tab) => [tab.tabId, tab]));
      const optimistic = orderedTabIds
        .map((tabId, position) => {
          const tab = byId.get(tabId);
          return tab ? { ...tab, position } : null;
        })
        .filter((tab): tab is TabState => tab !== null);
      const optimisticKey = optimistic.map((tab) => tab.tabId).join("|");

      if (optimistic.length === previousTabs.length) {
        setTabs(optimistic);
        appliedOptimisticReorder = true;
      }

      try {
        hydrateFromServer(
          await changeTabs(convId, { op: "reorder", orderedTabIds }),
        );
      } catch (err) {
        if (appliedOptimisticReorder) {
          setTabs((current) =>
            current.map((tab) => tab.tabId).join("|") === optimisticKey
              ? previousTabs
              : current,
          );
        }
        throw err;
      }
    },
    [hydrateFromServer],
  );

  const pushSnapshot = useCallback(
    (tabId: string, data: Record<string, unknown>) => {
      setTabs((prev) =>
        prev.map((tab) => {
          if (tab.tabId !== tabId) return tab;
          const snapshot: WorkspaceSnapshot = {
            workspaceType: tab.workspaceType,
            workspaceData: data,
          };
          const currentTabSnapshot: WorkspaceSnapshot = {
            workspaceType: tab.workspaceType,
            workspaceData: tab.workspaceData,
          };
          if (snapshotsEqual(currentTabSnapshot, snapshot)) return tab;

          const compactedCurrent = compactWorkspaceHistory(
            tab.history,
            tab.historyIndex,
          );
          const current =
            compactedCurrent.history[compactedCurrent.historyIndex] ?? null;
          if (current && snapshotsEqual(current, snapshot)) {
            return {
              ...tab,
              workspaceData: data,
              history: compactedCurrent.history,
              historyIndex: compactedCurrent.historyIndex,
            };
          }
          const truncated = compactedCurrent.history.slice(
            0,
            compactedCurrent.historyIndex + 1,
          );
          const compactedNext = compactWorkspaceHistory(
            [...truncated, snapshot],
            truncated.length,
          );
          return {
            ...tab,
            workspaceData: data,
            history: compactedNext.history,
            historyIndex: compactedNext.historyIndex,
          };
        }),
      );
    },
    [],
  );

  const stepHistory = useCallback((tabId: string, delta: -1 | 1) => {
    setTabs((prev) =>
      prev.map((tab) => {
        if (tab.tabId !== tabId) return tab;
        const newIndex = tab.historyIndex + delta;
        if (newIndex < 0 || newIndex >= tab.history.length) return tab;
        const snapshot = tab.history[newIndex];
        if (!snapshot) return tab;
        return {
          ...tab,
          workspaceData: snapshot.workspaceData,
          historyIndex: newIndex,
        };
      }),
    );
  }, []);

  const goBack = useCallback(
    (tabId: string) => stepHistory(tabId, -1),
    [stepHistory],
  );
  const goForward = useCallback(
    (tabId: string) => stepHistory(tabId, 1),
    [stepHistory],
  );

  const canGoBack = useCallback((tabId: string): boolean => {
    const tab = tabsRef.current.find((t) => t.tabId === tabId);
    return tab !== undefined && tab.historyIndex > 0;
  }, []);

  const canGoForward = useCallback((tabId: string): boolean => {
    const tab = tabsRef.current.find((t) => t.tabId === tabId);
    return tab !== undefined && tab.historyIndex < tab.history.length - 1;
  }, []);

  const resetForConversationSwitch = useCallback(() => {
    setTabs([]);
    setActiveTabIdState(null);
  }, []);

  const activeTab = useMemo<TabState | null>(() => {
    if (!activeTabId) return null;
    return tabs.find((t) => t.tabId === activeTabId) ?? null;
  }, [tabs, activeTabId]);

  return {
    tabs,
    activeTabId,
    activeTab,
    openTab,
    closeTab,
    setActiveTab,
    reorder,
    pushSnapshot,
    goBack,
    goForward,
    canGoBack,
    canGoForward,
    hydrateFromServer,
    resetForConversationSwitch,
  };
}
