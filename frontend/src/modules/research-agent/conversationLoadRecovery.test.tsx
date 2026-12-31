// @vitest-environment jsdom
import { act, useRef } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { ApiRequestError } from "@/api/response";
import { useResearchConversationLoader } from "./useResearchConversationLoader";

const client = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch: client.apiFetch }));
const noop = () => {};
const setSearchParams = vi.fn();
const startResearch = vi.fn();
const reattach = vi.fn(async () => false);

function Loader() {
  const lastApplied = useRef<string | null>(null);
  useResearchConversationLoader({
    projectId: "project",
    conversationId: null,
    urlConversationId: "gone",
    isStreaming: false,
    conversations: [],
    setMessages: noop,
    clearMessages: noop,
    setConversationId: noop,
    refreshConversations: noop,
    setSearchParams,
    resetForConversationSwitch: noop,
    hydrateFromServer: noop,
    lastAppliedToolCallIdRef: lastApplied,
    setConversationLoadErrorId: noop,
    resetComposer: noop,
    clearQueuedPrompts: noop,
    restoreQueuedPrompts: noop,
    startResearch,
    reattachToRun: reattach,
  });
  return null;
}

async function loadWith(error: Error) {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  client.apiFetch.mockRejectedValue(error);
  const root = createRoot(document.createElement("div"));
  await act(async () => root.render(<Loader />));
  await act(async () => root.unmount());
}

afterEach(() => {
  vi.clearAllMocks();
  vi.spyOn(console, "warn").mockRestore();
});

it("drops a conversation that no longer exists from the link and keeps the rest", async () => {
  await loadWith(
    new ApiRequestError({ status: 404, message: "Conversation not found" }),
  );
  expect(setSearchParams).toHaveBeenCalledOnce();
  const [update, options] = setSearchParams.mock.calls[0];
  const next: URLSearchParams = update(
    new URLSearchParams({
      conversation: "gone",
      page: "/projects/p/workspace",
    }),
  );
  expect(next.get("conversation")).toBeNull();
  expect(next.get("page")).toBe("/projects/p/workspace");
  expect(options).toEqual({ replace: true });
});

it("leaves the link alone when another conversation took its place", async () => {
  await loadWith(
    new ApiRequestError({ status: 404, message: "Conversation not found" }),
  );
  const [update] = setSearchParams.mock.calls[0];
  const next: URLSearchParams = update(
    new URLSearchParams({ conversation: "newer" }),
  );
  expect(next.get("conversation")).toBe("newer");
});

it("keeps the link when the load failed for another reason", async () => {
  vi.spyOn(console, "warn").mockImplementation(noop);
  await loadWith(new ApiRequestError({ status: 500, message: "Server error" }));
  expect(setSearchParams).not.toHaveBeenCalled();
});

it.each([
  { attached: false, answered: false, starts: 1 },
  { attached: true, answered: false, starts: 0 },
  { attached: false, answered: true, starts: 0 },
])(
  "resumes only an unanswered, idle signup conversation %o",
  async ({ attached, answered, starts }) => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
    reattach.mockResolvedValueOnce(attached);
    const prompt = {
      id: "first",
      role: "user",
      content: "My workflow",
      metadata_json: { signup_prompt: true },
    };
    const answer = { id: "second", role: "assistant", content: "Done" };
    client.apiFetch.mockImplementation(async (path: string) =>
      path.endsWith("/seed")
        ? { tabs: [] }
        : answered
          ? [prompt, answer]
          : [prompt],
    );
    const root = createRoot(document.createElement("div"));
    await act(async () => root.render(<Loader />));
    expect(startResearch).toHaveBeenCalledTimes(starts);
    if (starts)
      expect(startResearch).toHaveBeenCalledWith("", "project", "gone", {
        suppressUserMessage: true,
        resumeCheckpoint: true,
      });
    await act(async () => root.unmount());
  },
);
