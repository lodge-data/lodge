// @vitest-environment jsdom
import { act, useLayoutEffect, useRef, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { apiFetch } from "@/api/client";
import {
  useWorkspaceTabs,
  type WorkspaceTabsServerState,
} from "@/hooks/useWorkspaceTabs";
import { useResearchWorkspaceLifecycle } from "./useResearchWorkspaceLifecycle";
import { useResearchConversationLoader } from "./useResearchConversationLoader";
import type { ChatMessage } from "@/hooks/useResearchStream";
vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));
const noop = () => {};
const reattach = async () => false;
const conversations: { id: string }[] = [];
let host: HTMLDivElement, root: Root;
let frames: string[];
function Harness({ direct = true }: { direct?: boolean }) {
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [, setError] = useState<string | null>(null);
  const tabs = useWorkspaceTabs(conversationId);
  const initial = useRef(new Map());
  const urlWorkspaceKind = direct ? "app" : null;
  const urlWorkspaceId = direct ? "selected" : null;
  const lifecycle = useResearchWorkspaceLifecycle({
    conversationId,
    urlConversationId: "chat",
    urlWorkspaceKind,
    urlWorkspaceId,
    initialWorkspaceDataByKeyRef: initial,
    tabs: tabs.tabs,
    activeTab: tabs.activeTab,
    activeTabId: tabs.activeTabId,
    messages,
    openTab: tabs.openTab,
    pushSnapshot: tabs.pushSnapshot,
    hydrateFromServer: tabs.hydrateFromServer,
  });
  useResearchConversationLoader({
    projectId: "p",
    conversationId,
    urlConversationId: "chat",
    urlWorkspaceKind,
    urlWorkspaceId,
    isStreaming: false,
    conversations,
    setMessages,
    clearMessages: noop,
    setConversationId,
    refreshConversations: noop,
    setSearchParams: noop,
    resetForConversationSwitch: tabs.resetForConversationSwitch,
    hydrateFromServer: tabs.hydrateFromServer,
    lastAppliedToolCallIdRef: lifecycle.lastAppliedToolCallIdRef,
    setConversationLoadErrorId: setError,
    resetComposer: noop,
    clearQueuedPrompts: noop,
    restoreQueuedPrompts: noop,
    startResearch: vi.fn(),
    reattachToRun: reattach,
  });
  const frame = `${conversationId ?? ""}:${tabs.activeTab?.workspaceId ?? "none"}`;
  useLayoutEffect(() => {
    frames.push(frame);
  }, [frame]);
  return <output>{frame}</output>;
}
function state(active: string | null): WorkspaceTabsServerState {
  return {
    active_tab_id: active,
    tabs: active
      ? [
          {
            id: active,
            conversation_id: "chat",
            position: 0,
            workspace_kind: "app",
            workspace_id: active,
            workspace_name: active,
            opened_at: "2026-01-01",
            is_active: true,
          },
        ]
      : [],
  };
}
beforeEach(() => {
  vi.clearAllMocks();
  frames = [];
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});
it.each(["messages", "workspace"])(
  "commits the requested workspace once with its conversation when %s arrives last",
  async (last) => {
    let messages!: (value: unknown) => void,
      workspace!: (value: unknown) => void;
    const transcript = new Promise((resolve) => {
      messages = resolve;
    });
    const opened = new Promise((resolve) => {
      workspace = resolve;
    });
    vi.mocked(apiFetch).mockImplementation((async (path: string) =>
      path.endsWith("/tabs")
        ? opened
        : path.endsWith("/chat")
          ? transcript
          : []) as never);
    await act(async () => root.render(<Harness />));
    await act(async () => {
      if (last === "messages") workspace(state("selected"));
      else messages([]);
    });
    expect(host.textContent).toBe(":none");
    await act(async () => {
      if (last === "messages") messages([]);
      else workspace(state("selected"));
    });
    expect(host.textContent).toBe("chat:selected");
    expect(frames.filter((frame) => frame !== ":none")).toEqual([
      "chat:selected",
    ]);
    expect(
      vi
        .mocked(apiFetch)
        .mock.calls.filter(([path]) => String(path).endsWith("/tabs")),
    ).toHaveLength(1);
    expect(
      vi
        .mocked(apiFetch)
        .mock.calls.some(([path]) => String(path).endsWith("/seed")),
    ).toBe(false);
  },
);
it("restores the previous tabs for an ordinary conversation link", async () => {
  vi.mocked(apiFetch).mockImplementation((async (path: string) =>
    path.endsWith("/seed")
      ? { ...state("previous"), seed: null }
      : []) as never);
  await act(async () => root.render(<Harness direct={false} />));
  expect(host.textContent).toBe("chat:previous");
});
