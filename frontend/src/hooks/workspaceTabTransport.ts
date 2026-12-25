import { apiFetch } from "@/api/client";
import { getViewAs } from "@/api/viewAs";
import { defineSourceText } from "@/lib/i18n";
import type {
  WorkspaceKind,
  WorkspaceTabsServerState,
  WorkspaceTabsServerTab,
} from "./useWorkspaceTabs";

/** How a conversation's workspace tabs are kept.
 *
 * Normally the conversation saves them on the server, which answers every
 * change with the whole tab state. Viewing as someone may save nothing, so
 * there the tabs live in this browser tab for as long as the view lasts,
 * changed by the same rules the server applies. */

export type TabChange =
  | {
      op: "open";
      workspaceKind: WorkspaceKind;
      workspaceId: string;
      setActive: boolean;
      position?: number;
      newTab?: boolean;
    }
  | { op: "close"; tabId: string }
  | { op: "activate"; tabId: string }
  | { op: "reorder"; orderedTabIds: string[] };

/** The server's cap on open tabs per conversation. */
const MAX_OPEN_TABS = 50;

const EMPTY: WorkspaceTabsServerState = { tabs: [], active_tab_id: null };
let viewed: { sessionId: string; state: WorkspaceTabsServerState } | null =
  null;

export function changeTabs(
  conversationId: string | null,
  change: TabChange,
): Promise<WorkspaceTabsServerState> {
  const viewing = getViewAs();
  if (viewing) {
    const current =
      viewed?.sessionId === viewing.sessionId ? viewed.state : EMPTY;
    try {
      viewed = {
        sessionId: viewing.sessionId,
        state: applyTabChange(current, change),
      };
    } catch (error) {
      return Promise.reject(error);
    }
    return Promise.resolve(viewed.state);
  }
  if (!conversationId)
    return Promise.reject(
      new Error(defineSourceText("No conversation selected")),
    );
  const tabs = `/research/conversations/${conversationId}/tabs`;
  const send = (path: string, method: string, body?: unknown) =>
    apiFetch<WorkspaceTabsServerState>(path, {
      method,
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
  switch (change.op) {
    case "open":
      return send(tabs, "POST", {
        workspace_kind: change.workspaceKind,
        workspace_id: change.workspaceId,
        set_active: change.setActive,
        ...(change.newTab ? { new_tab: true } : {}),
        ...(change.position !== undefined ? { position: change.position } : {}),
      });
    case "close":
      return send(`${tabs}/${change.tabId}`, "DELETE");
    case "activate":
      return send(`${tabs}/active`, "PATCH", { tab_id: change.tabId });
    case "reorder":
      return send(`${tabs}/order`, "PATCH", {
        ordered_tab_ids: change.orderedTabIds,
      });
  }
}

function repacked(
  tabs: WorkspaceTabsServerTab[],
  activeId: string | null,
): WorkspaceTabsServerState {
  return {
    tabs: tabs.map((tab, position) => ({
      ...tab,
      position,
      is_active: tab.id === activeId,
    })),
    active_tab_id: activeId,
  };
}

/** ``change`` applied to ``state`` as the server applies it (see api/research/tabs.py). */
export function applyTabChange(
  state: WorkspaceTabsServerState,
  change: TabChange,
): WorkspaceTabsServerState {
  const tabs = [...state.tabs].sort((a, b) => a.position - b.position);
  switch (change.op) {
    case "open": {
      const existing = tabs.find(
        (tab) =>
          tab.workspace_kind === change.workspaceKind &&
          tab.workspace_id === change.workspaceId,
      );
      if (existing && !(change.newTab && change.workspaceKind === "ontology"))
        return repacked(
          tabs,
          change.setActive ? existing.id : state.active_tab_id,
        );
      if (tabs.length >= MAX_OPEN_TABS)
        throw new Error(
          defineSourceText(
            "This view already has {count} open tabs. Close one before opening another.",
            { count: MAX_OPEN_TABS },
          ),
        );
      const tab: WorkspaceTabsServerTab = {
        id: crypto.randomUUID(),
        conversation_id: "",
        position: 0,
        workspace_kind: change.workspaceKind,
        workspace_id: change.workspaceId,
        workspace_name: null,
        opened_at: new Date().toISOString(),
        is_active: false,
      };
      const at =
        change.position === undefined || change.position > tabs.length
          ? tabs.length
          : Math.max(0, change.position);
      tabs.splice(at, 0, tab);
      return repacked(tabs, change.setActive ? tab.id : state.active_tab_id);
    }
    case "close": {
      const at = tabs.findIndex((tab) => tab.id === change.tabId);
      if (at < 0) throw new Error(defineSourceText("Tab not found"));
      tabs.splice(at, 1);
      if (state.active_tab_id !== change.tabId)
        return repacked(tabs, state.active_tab_id);
      const fallback = tabs[at] ?? tabs[tabs.length - 1] ?? null;
      return repacked(tabs, fallback?.id ?? null);
    }
    case "activate":
      if (!tabs.some((tab) => tab.id === change.tabId))
        throw new Error(defineSourceText("Tab not found"));
      return repacked(tabs, change.tabId);
    case "reorder": {
      if (new Set(change.orderedTabIds).size !== change.orderedTabIds.length)
        throw new Error(defineSourceText("A tab is listed twice."));
      const open = new Set(tabs.map((tab) => tab.id));
      const requested = change.orderedTabIds.filter((id) => open.has(id));
      const chosen = new Set(requested);
      const next = requested[Symbol.iterator]();
      const byId = new Map(tabs.map((tab) => [tab.id, tab]));
      const order = tabs.map((tab) =>
        chosen.has(tab.id) ? (next.next().value as string) : tab.id,
      );
      return repacked(
        order.map((id) => byId.get(id) as WorkspaceTabsServerTab),
        state.active_tab_id,
      );
    }
  }
}
