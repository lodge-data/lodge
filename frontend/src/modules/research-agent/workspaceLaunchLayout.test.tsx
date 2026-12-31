// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it } from "vitest";
import { followChat, isChatLeftOpen, noteChatOpen } from "./begunChat";
import { useWorkspaceLaunchLayout } from "./useResearchViewDomEffects";

let root: Root;
let layout: ReturnType<typeof useWorkspaceLaunchLayout>;
const commits: boolean[] = [];
function Layout({
  page = false,
  workspace = false,
  restoredTabs = false,
  chatLeftOpen = false,
}: {
  page?: boolean;
  workspace?: boolean;
  restoredTabs?: boolean | null;
  chatLeftOpen?: boolean;
}) {
  layout = useWorkspaceLaunchLayout({
    urlWorkspaceKind: workspace ? "ontology" : null,
    urlWorkspaceId: workspace ? "studio" : null,
    collapseAgentOnLaunch: false,
    libraryRequested: false,
    pageRequested: page,
    restoredTabs,
    chatLeftOpen,
  });
  if (layout.ready) commits.push(layout.chatCollapsed);
  return null;
}
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  root = createRoot(document.createElement("div"));
  commits.length = 0;
});
afterEach(async () => {
  await act(async () => root.unmount());
});
it("loads a page link across the full pane with the chat closed", async () => {
  await act(async () => root.render(<Layout page />));
  expect(layout.chatCollapsed).toBe(true);
  expect(layout.workspaceStartsOpen).toBe(true);
  expect(layout.workspaceDefaultSize).toBe("100%");
  expect(commits.every(Boolean)).toBe(true);
});
it("opens the chat once the person asks for it", async () => {
  await act(async () => root.render(<Layout page />));
  await act(async () => layout.setChatCollapsed(false));
  expect(layout.chatCollapsed).toBe(false);
});
it("gives a direct workspace the full pane with chat collapsed", async () => {
  await act(async () => root.render(<Layout workspace />));
  expect(layout.chatCollapsed).toBe(true);
  expect(layout.workspaceDefaultSize).toBe("100%");
});
it("starts a blank chat with its workspace collapsed", async () => {
  await act(async () => root.render(<Layout />));
  expect(layout.chatCollapsed).toBe(false);
  expect(layout.workspaceStartsOpen).toBe(false);
  expect(layout.workspaceDefaultSize).toBe("0%");
});
it("decides nothing until the conversation's restore is known", async () => {
  await act(async () => root.render(<Layout restoredTabs={null} />));
  expect(layout.ready).toBe(false);
  expect(commits).toEqual([]);
});
it("reopens restored tabs in the full pane from the first ready render", async () => {
  await act(async () => root.render(<Layout restoredTabs={null} />));
  await act(async () => root.render(<Layout restoredTabs />));
  expect(layout.ready).toBe(true);
  expect(layout.workspaceDefaultSize).toBe("100%");
  // Never an open chat that a later effect collapses.
  expect(commits.every(Boolean)).toBe(true);
});
it("keeps the split it was restored with when tabs change later", async () => {
  await act(async () => root.render(<Layout restoredTabs={false} />));
  await act(async () => root.render(<Layout restoredTabs />));
  expect(layout.chatCollapsed).toBe(false);
  expect(layout.workspaceDefaultSize).toBe("0%");
});
it("keeps the chat open when the agent switches branch beside an open app", async () => {
  await act(async () => root.render(<Layout restoredTabs={null} chatLeftOpen />));
  await act(async () => root.render(<Layout restoredTabs chatLeftOpen />));
  expect(layout.chatCollapsed).toBe(false);
});
it("remembers an open chat only once its agent has switched branch", () => {
  noteChatOpen("chat", true);
  expect(isChatLeftOpen("chat")).toBe(false);
  followChat("chat");
  expect(isChatLeftOpen("chat")).toBe(true);
  noteChatOpen("chat", false);
  expect(isChatLeftOpen("chat")).toBe(false);
});
