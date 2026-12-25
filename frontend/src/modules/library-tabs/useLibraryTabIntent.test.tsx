// @vitest-environment jsdom
import { StrictMode, useEffect, useState, act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, useSearchParams } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { setViewAs } from "@/api/viewAs";
import { viewAsSomeone } from "@/api/viewAsTestSession";
import { useLibraryTabIntent } from "./useLibraryTabIntent";
const create = vi.hoisted(() => vi.fn(async () => ({ id: "chat" })));
vi.mock("@/api/client", () => ({ apiFetch: create }));
beforeEach(() => {
  create.mockReset();
  create.mockResolvedValue({ id: "chat" });
});
const refresh = vi.fn();
function Harness() {
  const [projectId, setProjectId] = useState("p");
  const [search, setSearch] = useSearchParams();
  const [conversation, setConversation] = useState<string | null>(null);
  const id = search.get("conversation");
  useEffect(() => {
    setConversation(id);
  }, [id]);
  useLibraryTabIntent({
    projectId,
    conversationId: conversation,
    urlConversationId: id,
    libraryRequested: search.get("library") === "1",
    hasPages: true,
    setSearchParams: setSearch,
    refreshConversations: refresh,
  });
  return (
    <>
      <button onClick={() => setSearch({})}>New chat</button>
      <button onClick={() => setSearch({ library: "1" })}>Open Library</button>
      <button
        onClick={() => {
          setProjectId("q");
          setSearch({ library: "1" });
        }}
      >
        Switch project
      </button>
      <output>
        {conversation}:{search.toString()}
      </output>
    </>
  );
}
it("commits one conversation URL before hydration and consumes the Library intent without resetting it", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <StrictMode>
          <MemoryRouter initialEntries={["/?library=1"]}>
            <Harness />
          </MemoryRouter>
        </StrictMode>,
      ),
    );
    expect(host.querySelector("output")!.textContent).toBe(
      "chat:conversation=chat",
    );
    expect(create).toHaveBeenCalledTimes(1);
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});

it("creates a fresh tabset after New chat instead of reopening the previous Library conversation", async () => {
  create.mockClear();
  create
    .mockResolvedValueOnce({ id: "first" })
    .mockResolvedValueOnce({ id: "second" });
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <StrictMode>
          <MemoryRouter initialEntries={["/?library=1"]}>
            <Harness />
          </MemoryRouter>
        </StrictMode>,
      ),
    );
    expect(host.querySelector("output")!.textContent).toBe(
      "first:conversation=first",
    );
    await act(async () =>
      host.querySelector<HTMLButtonElement>("button")!.click(),
    );
    await act(async () =>
      host.querySelectorAll<HTMLButtonElement>("button")[1].click(),
    );
    expect(host.querySelector("output")!.textContent).toBe(
      "second:conversation=second",
    );
    expect(create).toHaveBeenCalledTimes(2);
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});

it("does not reuse a pending creation from a different project", async () => {
  let resolveFirst!: (value: { id: string }) => void;
  create
    .mockImplementationOnce(
      () =>
        new Promise<{ id: string }>((resolve) => {
          resolveFirst = resolve;
        }),
    )
    .mockResolvedValueOnce({ id: "q-chat" });
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <StrictMode>
          <MemoryRouter initialEntries={["/?library=1"]}>
            <Harness />
          </MemoryRouter>
        </StrictMode>,
      ),
    );
    await act(async () =>
      host.querySelectorAll<HTMLButtonElement>("button")[2].click(),
    );
    await act(async () => resolveFirst({ id: "stale-p-chat" }));
    expect(host.querySelector("output")!.textContent).toBe(
      "q-chat:conversation=q-chat",
    );
    expect(create).toHaveBeenCalledTimes(2);
    expect(create).toHaveBeenLastCalledWith("/research/conversations", {
      method: "POST",
      body: JSON.stringify({ project_id: "q", title: null }),
    });
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});

it("opens the Library in the unsaved chat while viewing as someone", async () => {
  create.mockClear();
  viewAsSomeone();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <MemoryRouter initialEntries={["/?library=1&new=1"]}>
          <Harness />
        </MemoryRouter>,
      ),
    );
    expect(create).not.toHaveBeenCalled();
    expect(host.querySelector("output")!.textContent).toBe(":library=1&new=1");
  } finally {
    setViewAs(null);
    await act(async () => root.unmount());
    host.remove();
  }
});
