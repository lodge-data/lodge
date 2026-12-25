import { describe, expect, it } from "vitest";

import { createActiveTabSwitcher } from "./activeTabSwitcher";
import type { WorkspaceTabsServerState } from "./useWorkspaceTabs";

function serverState(activeTabId: string): WorkspaceTabsServerState {
  return { tabs: [], active_tab_id: activeTabId };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/** A fake server that answers each switch only when the test says so,
 *  recording the order in which switches actually reached it. */
function harness(initialActive: string | null) {
  let active = initialActive;
  const hydrated: WorkspaceTabsServerState[] = [];
  const received: string[] = [];
  const replies = new Map<string, ReturnType<typeof deferred<WorkspaceTabsServerState>>>();
  const switcher = createActiveTabSwitcher({
    getActive: () => active,
    setActive: (tabId) => {
      active = tabId;
    },
    hydrate: (state) => {
      hydrated.push(state);
      active = state.active_tab_id;
    },
  });
  const reply = (tabId: string) => {
    if (!replies.has(tabId)) replies.set(tabId, deferred());
    return replies.get(tabId)!;
  };
  const switchTo = (tabId: string) =>
    switcher(tabId, () => {
      received.push(tabId);
      return reply(tabId).promise;
    });
  const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
  return { switchTo, reply, flush, hydrated, received, active: () => active };
}

describe("active tab switching", () => {
  it("shows the clicked tab before the server answers", async () => {
    const tabs = harness("a");

    const pending = tabs.switchTo("b");

    expect(tabs.active()).toBe("b");
    await tabs.flush();
    tabs.reply("b").resolve(serverState("b"));
    await pending;
    expect(tabs.hydrated).toEqual([serverState("b")]);
  });

  it("leaves the server on the newest click, never an earlier one", async () => {
    const tabs = harness("a");

    const toB = tabs.switchTo("b");
    await tabs.flush();
    const toC = tabs.switchTo("c");
    const toD = tabs.switchTo("d");
    await tabs.flush();

    expect(tabs.received).toEqual(["b"]);
    tabs.reply("b").resolve(serverState("b"));
    await toB;
    await tabs.flush();
    expect(tabs.active()).toBe("d");
    expect(tabs.received).toEqual(["b", "d"]);
    tabs.reply("d").resolve(serverState("d"));
    await Promise.all([toC, toD]);
    expect(tabs.active()).toBe("d");
    expect(tabs.hydrated).toEqual([serverState("d")]);
  });

  it("returns to the tab the server holds when it refuses the switch", async () => {
    const tabs = harness("a");
    const refusal = new Error("Tab not found");

    const toB = tabs.switchTo("b");
    await tabs.flush();
    tabs.reply("b").reject(refusal);

    await expect(toB).rejects.toBe(refusal);
    expect(tabs.active()).toBe("a");
  });

  it("does not undo a later click when an earlier switch fails", async () => {
    const tabs = harness("a");

    const toB = tabs.switchTo("b");
    await tabs.flush();
    const toC = tabs.switchTo("c");
    tabs.reply("b").reject(new Error("network"));
    await expect(toB).rejects.toThrow("network");
    await tabs.flush();
    tabs.reply("c").resolve(serverState("c"));
    await toC;

    expect(tabs.active()).toBe("c");
    expect(tabs.received).toEqual(["b", "c"]);
  });

  it("rolls a failed later click back to what the server confirmed", async () => {
    const tabs = harness("a");

    const toB = tabs.switchTo("b");
    await tabs.flush();
    const toC = tabs.switchTo("c");
    tabs.reply("b").resolve(serverState("b"));
    await toB;
    await tabs.flush();
    tabs.reply("c").reject(new Error("network"));

    await expect(toC).rejects.toThrow("network");
    expect(tabs.active()).toBe("b");
  });
});
