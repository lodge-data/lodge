import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch }));

import {
  closeAppIdeSession,
  createAppIdeSession,
  fetchAppIdeSessionStatus,
  saveAppIdeSession,
} from "./api";

describe("app IDE session API", () => {
  beforeEach(() => apiFetch.mockReset());

  it("uses the workspace-scoped session lifecycle endpoints", async () => {
    apiFetch.mockResolvedValue(undefined);
    await createAppIdeSession("workspace-1");
    await fetchAppIdeSessionStatus("workspace-1", "session-1");
    await saveAppIdeSession("workspace-1", "session-1");
    await closeAppIdeSession("workspace-1", "session-1");

    expect(apiFetch).toHaveBeenNthCalledWith(
      1,
      "/app-workspaces/workspace-1/ide-sessions",
      { method: "POST" },
    );
    expect(apiFetch).toHaveBeenNthCalledWith(
      2,
      "/app-workspaces/workspace-1/ide-sessions/session-1",
      { signal: undefined },
    );
    expect(apiFetch).toHaveBeenNthCalledWith(
      3,
      "/app-workspaces/workspace-1/ide-sessions/session-1/save",
      { method: "POST" },
    );
    expect(apiFetch).toHaveBeenNthCalledWith(
      4,
      "/app-workspaces/workspace-1/ide-sessions/session-1",
      { method: "DELETE" },
    );
  });
});
