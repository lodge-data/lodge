import { describe, expect, it, vi } from "vitest";
import { dispatchAppWorkspaceCommand } from "./useAppWorkspaceAgentBridge";

describe("app workspace agent commands", () => {
  it("runs the current app preview after an approved control command", async () => {
    const run = vi.fn().mockResolvedValue({ ok: true });
    const setView = vi.fn();

    const result = await dispatchAppWorkspaceCommand({
      command: {
        action: "run_preview",
        run: true,
        workspace_id: "workspace-1",
        workspace_revision: 46,
      },
      workspaceId: "workspace-1",
      reload: vi.fn(),
      reloadBlockedMessage: "blocked",
      run,
      setView,
    });

    expect(result).toEqual({ ok: true });
    expect(run).toHaveBeenCalledWith(46, []);
    expect(setView).toHaveBeenCalledWith("preview");
  });

  it("refuses to run without the exact saved revision", async () => {
    const run = vi.fn();

    const result = await dispatchAppWorkspaceCommand({
      command: { run: true, workspace_id: "workspace-1" },
      workspaceId: "workspace-1",
      reload: vi.fn(),
      reloadBlockedMessage: "blocked",
      run,
      setView: vi.fn(),
    });

    expect(result).toEqual({
      ok: false,
      message: "The preview command is missing its saved workspace revision.",
    });
    expect(run).not.toHaveBeenCalled();
  });

  it("refuses to run a command targeting another app workspace", async () => {
    const run = vi.fn();

    const result = await dispatchAppWorkspaceCommand({
      command: { run: true, workspace_id: "workspace-2" },
      workspaceId: "workspace-1",
      reload: vi.fn(),
      reloadBlockedMessage: "blocked",
      run,
      setView: vi.fn(),
    });

    expect(result).toEqual({
      ok: false,
      message: "The preview command targets a different app workspace.",
    });
    expect(run).not.toHaveBeenCalled();
  });
});
