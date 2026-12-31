// @vitest-environment jsdom
import { act, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { useResearchConversationLoader } from "./useResearchConversationLoader";
vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));
const noop = () => {};
const reattach = async () => false;
const conversations: { id: string }[] = [];
function Creation({ launching }: { launching: boolean }) {
  const [conversationId, setConversationId] = useState<string | null>(
    "created",
  );
  const lastApplied = useRef<string | null>(null);
  useResearchConversationLoader({
    projectId: "project",
    conversationId,
    urlConversationId: null,
    urlWorkspaceKind: launching ? "ontology" : null,
    urlWorkspaceId: launching ? "studio" : null,
    isStreaming: false,
    conversations,
    setMessages: noop,
    clearMessages: noop,
    setConversationId,
    refreshConversations: noop,
    setSearchParams: noop,
    resetForConversationSwitch: noop,
    hydrateFromServer: noop,
    lastAppliedToolCallIdRef: lastApplied,
    setConversationLoadErrorId: noop,
    resetComposer: noop,
    clearQueuedPrompts: noop,
    restoreQueuedPrompts: noop,
    startResearch: vi.fn(),
    reattachToRun: reattach,
  });
  return <output>{conversationId ?? "cleared"}</output>;
}
for (const launching of [true, false]) {
  it(
    launching
      ? "keeps a newly created workspace conversation while its URL update is pending"
      : "still clears a chat when navigation removes its conversation",
    async () => {
      Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
      const host = document.createElement("div"),
        root = createRoot(host);
      try {
        await act(async () => root.render(<Creation launching={launching} />));
        expect(host.textContent).toBe(launching ? "created" : "cleared");
      } finally {
        await act(async () => root.unmount());
      }
    },
  );
}
