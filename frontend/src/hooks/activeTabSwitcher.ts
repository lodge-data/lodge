import type { WorkspaceTabsServerState } from "./useWorkspaceTabs";

interface ActiveTabSwitcherDeps {
  getActive: () => string | null;
  setActive: (tabId: string | null) => void;
  hydrate: (state: WorkspaceTabsServerState) => void;
}

/** Tab switching that never waits on the server.
 *
 * The pane flips to the clicked tab at once and the server is told in
 * the background. Waiting on that round trip put a network hop, a lock
 * on the conversation row (held by any agent run writing to the chat)
 * and an access check of every open tab between each click and the
 * switch.
 *
 * Requests go out one at a time, newest wins. Two switches in flight
 * together can reach the server in either order, which would leave it
 * remembering an older tab than the one on screen (and reopen that one
 * on reload). So a click made while a request is out waits for it, and
 * clicks superseded in the meantime are never sent at all.
 *
 * Only the newest switch's outcome touches the pane: a response for an
 * earlier click cannot yank it back, and a failure returns to the tab
 * the server last confirmed, only if nothing has been clicked since. */
export function createActiveTabSwitcher({
  getActive,
  setActive,
  hydrate,
}: ActiveTabSwitcherDeps) {
  let latestTicket = 0;
  let inFlight = 0;
  let confirmed: string | null = null;
  let queue: Promise<void> = Promise.resolve();
  return async (
    tabId: string,
    send: () => Promise<WorkspaceTabsServerState>,
  ): Promise<void> => {
    const ticket = ++latestTicket;
    // With nothing outstanding the pane shows what the server holds,
    // including switches made elsewhere (the agent's tab tools).
    if (inFlight === 0) confirmed = getActive();
    inFlight += 1;
    setActive(tabId);
    const request = queue.then(async () => {
      if (ticket !== latestTicket) return;
      const state = await send();
      confirmed = state.active_tab_id;
      if (ticket === latestTicket) hydrate(state);
    });
    queue = request.catch(() => undefined);
    try {
      await request;
    } catch (error) {
      if (ticket === latestTicket) setActive(confirmed);
      throw error;
    } finally {
      inFlight -= 1;
    }
  };
}
