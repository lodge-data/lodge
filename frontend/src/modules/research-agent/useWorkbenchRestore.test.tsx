// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { followChat } from "./begunChat";
import { useWorkbenchRestore } from "./useWorkbenchRestore";

let finishDownload: () => void;
vi.mock("@/hooks/useProjectEntitlements", () => ({
  useProjectEntitlements: () => ({ loading: false }),
}));
vi.mock("@/modules/library-tabs/useAssetTabsScope", () => ({
  useAssetTabsScope: () => ({ storageKey: "tabs" }),
}));
vi.mock("@/modules/library-tabs/workbenchChunks", () => ({
  preloadAssetPage: () => Promise.resolve(),
  LazyWorkspaceTabSet: {
    preload: () => new Promise<void>((resolve) => (finishDownload = resolve)),
  },
}));

const at = (conversationId: string | null) => ({
  projectId: "project",
  conversationId,
  urlConversationId: conversationId,
  pendingUrlConversationLoad: false,
  hasWorkspaceTabs: false,
  requestedPage: null,
  explicitRequest: false,
  begunChat: null as string | null,
});

let root: Root;
let latest: ReturnType<typeof useWorkbenchRestore>;

function Probe(props: ReturnType<typeof at>) {
  latest = useWorkbenchRestore(props);
  return null;
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  window.sessionStorage.clear();
  root = createRoot(document.createElement("div"));
});

afterEach(() => act(async () => root.unmount()));

const show = (conversationId: string | null) =>
  act(async () => root.render(<Probe {...at(conversationId)} />));

it("keeps a chat that just began on screen, however late the page code arrives", async () => {
  await show(null);
  // The first message created the chat before the download finished.
  await show("new-chat");
  expect(latest).toBeNull();
  await act(async () => finishDownload());
  expect(latest?.fallbackToLibrary).toBe(false);
});

it("opens the Library over an older chat with nothing to restore", async () => {
  await show("old-chat");
  await act(async () => finishDownload());
  expect(latest?.fallbackToLibrary).toBe(true);
});

it("opens on a chat another page just started", async () => {
  await act(async () => root.render(<Probe {...at("begun")} begunChat="begun" />));
  await act(async () => finishDownload());
  expect(latest?.fallbackToLibrary).toBe(false);
});

it("stays on a chat whose agent switched branch", async () => {
  followChat("switched");
  await show("switched");
  await act(async () => finishDownload());
  expect(latest?.fallbackToLibrary).toBe(false);
});
