import { useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { setApiFetchTransport } from "../../src/api/client";
import { useWorkspaceTabs } from "../../src/hooks/useWorkspaceTabs";
import { useResearchConversationLoader } from "../../src/modules/research-agent/useResearchConversationLoader";
import { useResearchWorkspaceLifecycle } from "../../src/modules/research-agent/useResearchWorkspaceLifecycle";
import { WorkspaceTabStrip } from "../../src/modules/research-agent/WorkspaceTabStrip";
import type { ChatMessage } from "../../src/hooks/useResearchStream";
import "../../src/index.css";
let releaseMessages!: () => void, releaseWorkspace!: () => void;
const messages = new Promise<void>((resolve) => {
  releaseMessages = resolve;
});
const workspace = new Promise<void>((resolve) => {
  releaseWorkspace = resolve;
});
const noop = () => {};
const conversations: { id: string }[] = [];
const state = {
  active_tab_id: "selected",
  tabs: [
    {
      id: "selected",
      conversation_id: "conversation",
      position: 0,
      workspace_kind: "app",
      workspace_id: "selected",
      workspace_name: "Selected workspace",
      opened_at: "2026-10-25",
      is_active: true,
    },
  ],
};
setApiFetchTransport(async (path, init) => {
  if (
    path === "/research/conversations/conversation/tabs" &&
    init.method === "POST"
  ) {
    await workspace;
    return Response.json(state);
  }
  if (path === "/research/conversations/conversation") {
    await messages;
    return Response.json([]);
  }
  if (path.endsWith("/seed"))
    throw Error("An explicit launch must not restore another active tab");
  if (path.includes("/snapshots")) return Response.json([]);
  if (path === "/i18n/locales") return Response.json([]);
  return Response.json({});
});
export function Proof() {
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [transcript, setMessages] = useState<ChatMessage[]>([]);
  const [, setError] = useState<string | null>(null);
  const tabs = useWorkspaceTabs(conversationId);
  const initial = useRef(new Map());
  const lifecycle = useResearchWorkspaceLifecycle({
    conversationId,
    urlConversationId: "conversation",
    urlWorkspaceKind: "app",
    urlWorkspaceId: "selected",
    initialWorkspaceDataByKeyRef: initial,
    tabs: tabs.tabs,
    activeTab: tabs.activeTab,
    activeTabId: tabs.activeTabId,
    messages: transcript,
    openTab: tabs.openTab,
    pushSnapshot: tabs.pushSnapshot,
    hydrateFromServer: tabs.hydrateFromServer,
  });
  const { loadingConversation } = useResearchConversationLoader({
    projectId: "project",
    conversationId,
    urlConversationId: "conversation",
    urlWorkspaceKind: "app",
    urlWorkspaceId: "selected",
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
    reattachToRun: async () => false,
  });
  return (
    <main className="flex h-screen flex-col">
      <div className="flex h-10 shrink-0 gap-3 border-b px-3">
        <button onClick={() => releaseMessages()}>Release transcript</button>
        <button onClick={() => releaseWorkspace()}>Release workspace</button>
      </div>
      <div data-testid="tabs" className="flex h-9 shrink-0 border-b">
        <WorkspaceTabStrip
          tabs={[
            {
              tabId: "library",
              href: "/projects/project/workspace",
              label: "Library",
            },
            ...tabs.tabs,
          ]}
          activeWork={[]}
          activeTabId={tabs.activeTabId}
          onSelectTab={(id) => void tabs.setActiveTab(id)}
          onCloseTab={noop}
          onReorderTabs={noop}
          onRequestNewTab={noop}
        />
      </div>
      <output className="p-3" aria-label="Active workspace">
        {conversationId ?? ""}:{tabs.activeTab?.workspaceId ?? "none"}
      </output>
      {loadingConversation && (
        <div role="status" className="grid flex-1 place-items-center">
          Opening workspace…
        </div>
      )}
    </main>
  );
}
createRoot(document.getElementById("root")!).render(<Proof />);
