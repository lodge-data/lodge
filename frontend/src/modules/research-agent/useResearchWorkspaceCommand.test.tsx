// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { useResearchWorkspaceCommand } from "./useResearchWorkspaceCommand";
import type { WorkspaceTabRefs } from "./WorkspacePanel";
const error = vi.hoisted(() => vi.fn());
vi.mock("sonner", () => ({ toast: { error } }));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

afterEach(() => {
  error.mockClear();
});

it("keeps dispatch stable and targets the selected workspace", async () => {
  const root = createRoot(document.createElement("div"));
  const first = vi.fn(() => ({ ok: true }));
  const second = vi.fn(() => ({ ok: false, message: "Cannot run" }));
  const closeTab = vi.fn(async () => {});
  let command!: (value: Record<string, unknown>) => Promise<void>;
  function Harness({
    page,
    dispatch,
  }: {
    page: boolean;
    dispatch: typeof first;
  }) {
    command = useResearchWorkspaceCommand({
      activePage: page,
      activeTabId: "selected",
      activeRefs: {
        commandRef: { current: dispatch },
      } as unknown as WorkspaceTabRefs,
      closeTab,
    });
    return null;
  }
  try {
    await act(async () =>
      root.render(<Harness page={false} dispatch={first} />),
    );
    const stable = command;
    await command({ refresh: true });
    expect(first).toHaveBeenCalledWith({ refresh: true });
    await act(async () =>
      root.render(<Harness page={false} dispatch={second} />),
    );
    expect(command).toBe(stable);
    await command({ run: true });
    expect(second).toHaveBeenCalledWith({ run: true });
    expect(error).toHaveBeenCalledWith("Cannot run");
    await command({ close: true });
    expect(closeTab).toHaveBeenCalledWith("selected");
    await act(async () => root.render(<Harness page dispatch={second} />));
    await command({ run: true });
    expect(second).toHaveBeenCalledTimes(1);
    expect(error).toHaveBeenCalledWith(
      "Select a workspace tab to use workspace controls",
    );
  } finally {
    await act(async () => root.unmount());
  }
});

it("routes targeted background workspace commands even while a page like Library is active", async () => {
  const root = createRoot(document.createElement("div"));
  const appDispatch = vi.fn(() => ({ ok: true }));
  const refsByTabId = new Map<string, WorkspaceTabRefs>([
    [
      "tab-logistics",
      {
        commandRef: { current: appDispatch },
      } as unknown as WorkspaceTabRefs,
    ],
  ]);
  const tabs = [{ tabId: "tab-logistics", workspaceId: "ws-logistics" }];
  let command!: (value: Record<string, unknown>) => Promise<void>;
  function Harness() {
    command = useResearchWorkspaceCommand({
      activePage: true,
      activeTabId: null,
      activeRefs: undefined,
      tabs,
      refsByTabId,
      closeTab: vi.fn(async () => {}),
    });
    return null;
  }
  try {
    await act(async () => root.render(<Harness />));
    await command({ action: "update_files", workspace_id: "ws-logistics" });
    expect(appDispatch).toHaveBeenCalledWith({
      action: "update_files",
      workspace_id: "ws-logistics",
    });
    expect(error).not.toHaveBeenCalled();

    // Unmounted targeted workspace stays quiet when browsing Library
    await command({ action: "update_files", workspace_id: "ws-other" });
    expect(error).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
  }
});
