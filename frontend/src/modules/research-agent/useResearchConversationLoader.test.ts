// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";

import { setViewAs } from "@/api/viewAs";
import { viewAsSomeone } from "@/api/viewAsTestSession";

const client = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", async (actual) => ({
  ...(await actual<typeof import("@/api/client")>()),
  apiFetch: client.apiFetch,
}));
import { loadConversationWorkspace } from "./useResearchConversationLoader";

// Each test gets its own session: on-screen tabs are kept per session.
const view = (sessionId: string) => viewAsSomeone({ sessionId });
const loading = { current: "chat" };
const opened = (state: Awaited<ReturnType<typeof loadConversationWorkspace>>) =>
  state?.tabs.map((tab) => [tab.workspace_kind, tab.workspace_id]);

afterEach(() => {
  setViewAs(null);
  vi.clearAllMocks();
});

it("opens the linked workspace on screen only while viewing as someone", async () => {
  view("linked");
  const state = await loadConversationWorkspace({
    convId: "chat",
    loadingConvRef: loading,
    workspaceKind: "workflow_automation",
    workspaceId: "pipeline",
  });
  expect(opened(state)).toEqual([["workflow_automation", "pipeline"]]);
  expect(client.apiFetch).not.toHaveBeenCalled();
});

it("opens a conversation's seed on screen only while viewing as someone", async () => {
  view("seeded");
  client.apiFetch.mockResolvedValue({
    tabs: [],
    active_tab_id: null,
    seed: { workspace_kind: "document", workspace_id: "d" },
  });
  const state = await loadConversationWorkspace({
    convId: "chat",
    loadingConvRef: loading,
  });
  expect(opened(state)).toEqual([["document", "d"]]);
  expect(client.apiFetch).toHaveBeenCalledOnce();
  expect(client.apiFetch).toHaveBeenCalledWith(
    "/research/conversations/chat/seed",
  );
});

it("saves the linked workspace to the conversation for the signed-in person", async () => {
  client.apiFetch.mockResolvedValue({ tabs: [], active_tab_id: null });
  await loadConversationWorkspace({
    convId: "chat",
    loadingConvRef: loading,
    workspaceKind: "document",
    workspaceId: "d",
  });
  expect(client.apiFetch).toHaveBeenCalledWith(
    "/research/conversations/chat/tabs",
    expect.objectContaining({ method: "POST" }),
  );
});
