// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";

import { setViewAs } from "@/api/viewAs";
import type { WorkspaceTabsServerState } from "./useWorkspaceTabs";
import { applyTabChange, changeTabs } from "./workspaceTabTransport";

const EMPTY: WorkspaceTabsServerState = { tabs: [], active_tab_id: null };

function open(
  state: WorkspaceTabsServerState,
  workspaceId: string,
  extra: { setActive?: boolean; position?: number } = {},
) {
  return applyTabChange(state, {
    op: "open",
    workspaceKind: "document",
    workspaceId,
    setActive: extra.setActive ?? true,
    position: extra.position,
  });
}

const ids = (state: WorkspaceTabsServerState) =>
  state.tabs.map((tab) => tab.workspace_id);

afterEach(() => {
  setViewAs(null);
  vi.unstubAllGlobals();
});

describe("tab changes applied as the server applies them", () => {
  it("opens a workspace once, at the end or where asked", () => {
    let state = open(open(EMPTY, "a"), "b");
    state = open(state, "c", { position: 1 });
    const again = open(state, "a");

    expect(ids(state)).toEqual(["a", "c", "b"]);
    expect(state.tabs.map((tab) => tab.position)).toEqual([0, 1, 2]);
    expect(again.tabs).toHaveLength(3);
    expect(again.active_tab_id).toBe(state.tabs[0].id);
  });

  it("opens independent Data Map tabs only when explicitly requested", () => {
    const request = {
      op: "open" as const,
      workspaceKind: "ontology" as const,
      workspaceId: "p",
      setActive: true,
    };
    const first = applyTabChange(EMPTY, request);
    const second = applyTabChange(first, { ...request, newTab: true });
    expect(second.tabs).toHaveLength(2);
    expect(new Set(second.tabs.map((tab) => tab.id)).size).toBe(2);
    expect(applyTabChange(second, request).tabs).toHaveLength(2);
  });

  it("leaves the active tab alone when asked not to switch", () => {
    const first = open(EMPTY, "a");
    const state = open(first, "b", { setActive: false });

    expect(state.active_tab_id).toBe(first.active_tab_id);
  });

  it("closing the active tab activates the one now in its slot, else the previous", () => {
    const state = open(open(open(EMPTY, "a"), "b"), "c");
    const [a, b, c] = state.tabs;
    const middle = applyTabChange(
      applyTabChange(state, { op: "activate", tabId: b.id }),
      { op: "close", tabId: b.id },
    );
    const last = applyTabChange(state, { op: "close", tabId: c.id });

    expect(middle.active_tab_id).toBe(c.id);
    expect(last.active_tab_id).toBe(b.id);
    expect(ids(last)).toEqual(["a", "b"]);
    expect(
      applyTabChange(last, { op: "close", tabId: a.id }).active_tab_id,
    ).toBe(b.id);
  });

  it("reorders only the tabs it names and keeps the rest in place", () => {
    const state = open(open(open(EMPTY, "a"), "b"), "c");
    const [a, , c] = state.tabs;

    const moved = applyTabChange(state, {
      op: "reorder",
      orderedTabIds: [c.id, "gone", a.id],
    });

    expect(ids(moved)).toEqual(["c", "b", "a"]);
    expect(() =>
      applyTabChange(state, { op: "reorder", orderedTabIds: [a.id, a.id] }),
    ).toThrow();
  });

  it("refuses an unknown tab and more than fifty open tabs", () => {
    let state = EMPTY;
    for (let n = 0; n < 50; n += 1) state = open(state, String(n));

    expect(() => open(state, "one more")).toThrow();
    expect(() =>
      applyTabChange(state, { op: "activate", tabId: "missing" }),
    ).toThrow();
  });
});

describe("keeping tabs while viewing as someone", () => {
  it("keeps them in this tab without a conversation or any request", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    setViewAs({
      token: "t",
      sessionId: "s1",
      projectId: "p1",
      tenantId: null,
      label: "Theo Harlan",
      withheld: 0,
    });

    await changeTabs(null, {
      op: "open",
      workspaceKind: "ontology",
      workspaceId: "p1",
      setActive: true,
    });
    const state = await changeTabs(null, {
      op: "open",
      workspaceKind: "document",
      workspaceId: "d1",
      setActive: true,
    });

    expect(ids(state)).toEqual(["p1", "d1"]);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("starts empty for another session", async () => {
    const view = {
      token: "t",
      projectId: "p1",
      tenantId: null,
      label: "Theo Harlan",
      withheld: 0,
    };
    setViewAs({ ...view, sessionId: "s1" });
    await changeTabs(null, {
      op: "open",
      workspaceKind: "document",
      workspaceId: "d1",
      setActive: true,
    });
    setViewAs({ ...view, sessionId: "s2" });

    const state = await changeTabs(null, {
      op: "open",
      workspaceKind: "document",
      workspaceId: "d2",
      setActive: true,
    });

    expect(ids(state)).toEqual(["d2"]);
  });

  it("still needs a conversation outside a view", async () => {
    await expect(
      changeTabs(null, { op: "close", tabId: "x" }),
    ).rejects.toThrow();
  });
});
