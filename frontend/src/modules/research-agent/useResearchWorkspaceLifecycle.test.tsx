// @vitest-environment jsdom
import { act, useRef } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { ApiRequestError } from "@/api/client";
import { setViewAs } from "@/api/viewAs";
import { viewAsSomeone } from "@/api/viewAsTestSession";
import type { ChatMessage } from "@/hooks/useResearchStream";
import type { TabState } from "@/hooks/useWorkspaceTabs";

const sonner = vi.hoisted(() => ({ toast: { error: vi.fn() } }));
vi.mock("sonner", () => sonner);
const snapshots = vi.hoisted(() => ({
  listWorkspaceSnapshots: vi.fn(),
  createWorkspaceSnapshot: vi.fn(),
}));
vi.mock("@/modules/snapshots/api", () => snapshots);
import { useResearchWorkspaceLifecycle } from "./useResearchWorkspaceLifecycle";
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const TABS: TabState[] = [
  {
    tabId: "tab",
    position: 0,
    workspaceKind: "workflow_automation",
    workspaceType: "workflow_automation",
    workspaceId: "pipeline",
    workspaceName: "Pipeline",
    workspaceData: { node: "a" },
    history: [],
    historyIndex: 0,
  } as unknown as TabState,
];
const noop = vi.fn();
const openTab = vi.fn(async () => {});

function chat(result: unknown): ChatMessage[] {
  return [
    {
      role: "assistant",
      blocks: [
        {
          type: "tool_result",
          tool: "control_app_workspace",
          toolCallId: "call",
          result,
        },
      ],
    } as unknown as ChatMessage,
  ];
}

function Harness({ messages = [] }: { messages?: ChatMessage[] }) {
  const initial = useRef(new Map<string, Record<string, unknown>>());
  useResearchWorkspaceLifecycle({
    conversationId: "conversation",
    urlConversationId: "conversation",
    urlWorkspaceKind: null,
    urlWorkspaceId: null,
    initialWorkspaceDataByKeyRef: initial,
    tabs: TABS,
    activeTab: TABS[0],
    activeTabId: "tab",
    messages,
    openTab,
    pushSnapshot: noop,
    hydrateFromServer: noop,
  });
  return null;
}

async function restore(messages?: ChatMessage[]) {
  const root = createRoot(document.createElement("div"));
  await act(async () => root.render(<Harness messages={messages} />));
  await act(async () => {});
  await act(async () => root.unmount());
}

beforeEach(() => {
  vi.clearAllMocks();
  snapshots.listWorkspaceSnapshots.mockRejectedValue(
    new ApiRequestError({ status: 404, message: "Pipeline not found" as never }),
  );
  snapshots.createWorkspaceSnapshot.mockResolvedValue({});
});
afterEach(() => setViewAs(null));

it("tells the signed-in person when a tab's snapshot cannot be restored", async () => {
  await restore();
  expect(sonner.toast.error).toHaveBeenCalledWith(
    "Workspace snapshot could not be restored: Pipeline not found",
  );
});

it("skips a tab the viewed person cannot open, without a toast or a save", async () => {
  viewAsSomeone();
  await restore();
  expect(snapshots.listWorkspaceSnapshots).toHaveBeenCalledOnce();
  expect(sonner.toast.error).not.toHaveBeenCalled();
  expect(snapshots.createWorkspaceSnapshot).not.toHaveBeenCalled();
  expect(noop).not.toHaveBeenCalled();
});

it("still reports a server failure while viewing as someone", async () => {
  viewAsSomeone();
  snapshots.listWorkspaceSnapshots.mockRejectedValue(
    new ApiRequestError({ status: 500, message: "Server error" as never }),
  );
  await restore();
  expect(sonner.toast.error).toHaveBeenCalledWith(
    "Workspace snapshot could not be restored: Server error",
  );
});

it("opens the app the AI asks to run, so it is not left waiting for a person", async () => {
  await restore(
    chat({ command: { action: "run_preview", workspace_id: "app-1" } }),
  );
  expect(openTab).toHaveBeenCalledExactlyOnceWith({
    workspaceKind: "app",
    workspaceId: "app-1",
    setActive: true,
  });
});

it("leaves the tabs alone when the AI only edits an app", async () => {
  await restore(
    chat({ command: { action: "update_files", workspace_id: "app-1" } }),
  );
  expect(openTab).not.toHaveBeenCalled();
});
