import { beforeEach, expect, it, vi } from "vitest";
import { apiFetch } from "@/api/client";
import { invalidateApiContext } from "@/api/readScope";
import {
  openConversationWorkspace,
  createWorkspaceConversationOnce,
  ensureWorkspaceConversation,
} from "./workspaceTabRequests";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));
beforeEach(() => vi.clearAllMocks());

it("deduplicates a pending creation but honors an explicit New chat after it completes", async () => {
  vi.mocked(apiFetch)
    .mockResolvedValueOnce({ id: "first" })
    .mockResolvedValueOnce({ id: "new" });
  const first = createWorkspaceConversationOnce("new-chat-project");
  expect(createWorkspaceConversationOnce("new-chat-project")).toBe(first);
  expect(await first).toEqual({ id: "first" });
  expect(await createWorkspaceConversationOnce("new-chat-project")).toEqual({
    id: "first",
  });
  const selected = vi.fn();
  expect(
    await ensureWorkspaceConversation({
      projectId: "new-chat-project",
      conversationId: null,
      urlConversationId: null,
      forceNew: true,
      select: selected,
      onCreated: vi.fn(),
    }),
  ).toBe("new");
  expect(selected).toHaveBeenCalledWith("new");
  expect(apiFetch).toHaveBeenCalledTimes(2);
});
it("does not reuse a recent conversation across an auth or branch boundary", async () => {
  vi.mocked(apiFetch)
    .mockResolvedValueOnce({ id: "old-scope" })
    .mockResolvedValueOnce({ id: "new-scope" });
  expect(await createWorkspaceConversationOnce("scope-project")).toEqual({
    id: "old-scope",
  });
  invalidateApiContext();
  expect(await createWorkspaceConversationOnce("scope-project")).toEqual({
    id: "new-scope",
  });
  expect(apiFetch).toHaveBeenCalledTimes(2);
});

it("discards an open response after the user leaves its conversation", async () => {
  let reply!: (state: unknown) => void;
  vi.mocked(apiFetch).mockReturnValueOnce(
    new Promise((resolve) => {
      reply = resolve;
    }) as never,
  );
  let current = true;
  const hydrate = vi.fn(),
    push = vi.fn(),
    initial = new Map();
  const pending = openConversationWorkspace({
    convId: "old",
    kind: "app",
    workspaceId: "app",
    setActive: true,
    initialData: { workspace_id: "app" },
    initialDataByKey: initial,
    hydrateFromServer: hydrate,
    pushSnapshot: push,
    isCurrent: () => current,
  });
  current = false;
  reply({ tabs: [], active_tab_id: null });
  await pending;
  expect(hydrate).not.toHaveBeenCalled();
  expect(push).not.toHaveBeenCalled();
  expect(initial.size).toBe(0);
});
