import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, readSessionUser, getViewAs } = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  readSessionUser: vi.fn(),
  getViewAs: vi.fn(),
}));
vi.mock("@/api/client", () => ({ apiFetch }));
vi.mock("@/providers/AuthProvider", () => ({ readSessionUser }));
vi.mock("@/api/viewAs", () => ({ getViewAs }));

const LODGE_USER = {
  user_id: "user-1",
  email: "dana@example.com",
  display_name: "Dana Reyes",
  is_admin: false,
};

import { AppRequestValidationError, dispatchRpc } from "./appRpcDispatch";

describe("workspace preview getViewer", () => {
  beforeEach(() => {
    readSessionUser.mockResolvedValue(LODGE_USER);
    getViewAs.mockReturnValue(null);
  });
  afterEach(() => {
    apiFetch.mockReset();
    readSessionUser.mockReset();
    getViewAs.mockReset();
  });

  it("reports the previewing Lodge user's readable linked records", async () => {
    apiFetch.mockResolvedValue({
      linked_records: [{ entity_id: "e1", entity_type: "staff_member", name: "Coach T" }],
    });
    const signal = new AbortController().signal;

    await expect(
      dispatchRpc("project 1", { type: "rpc", id: 1, method: "viewer", args: {} }, signal),
    ).resolves.toEqual({
      signedIn: false,
      preview: true,
      tiles: {},
      linkedRecords: [{ entityId: "e1", entityType: "staff_member", name: "Coach T" }],
      // No workspace, so no publication whose source projects it could read.
      sourceProjectIds: [],
      user: { id: "user-1", displayName: "Dana Reyes", email: "dana@example.com" },
    });
    expect(apiFetch).toHaveBeenCalledWith(
      "/projects/project%201/access/me/linked-records",
      { signal },
    );
  });

  it("reports no linked records for a user who has none", async () => {
    apiFetch.mockResolvedValue({ linked_records: [] });

    await expect(
      dispatchRpc(
        "project-1",
        { type: "rpc", id: 2, method: "viewer", args: {} },
        new AbortController().signal,
      ),
    ).resolves.toEqual({
      signedIn: false,
      preview: true,
      tiles: {},
      linkedRecords: [],
      sourceProjectIds: [],
      user: { id: "user-1", displayName: "Dana Reyes", email: "dana@example.com" },
    });
  });

  it("names no user while an administrator views the project as someone", async () => {
    apiFetch.mockResolvedValue({ linked_records: [] });
    getViewAs.mockReturnValue({ token: "t", sessionId: "s", projectId: "project-1" });

    const viewer = await dispatchRpc(
      "project-1",
      { type: "rpc", id: 5, method: "viewer", args: {} },
      new AbortController().signal,
    );

    expect(viewer).toMatchObject({ signedIn: false, preview: true, user: null });
    expect(readSessionUser).not.toHaveBeenCalled();
  });

  it("names no user when the session has ended", async () => {
    apiFetch.mockResolvedValue({ linked_records: [] });
    readSessionUser.mockResolvedValue(null);

    await expect(
      dispatchRpc(
        "project-1",
        { type: "rpc", id: 6, method: "viewer", args: {} },
        new AbortController().signal,
      ),
    ).resolves.toMatchObject({ signedIn: false, preview: true, user: null });
  });

  it("surfaces a failed read instead of reporting an empty list", async () => {
    apiFetch.mockRejectedValue(new Error("Project not found"));

    await expect(
      dispatchRpc(
        "project-1",
        { type: "rpc", id: 3, method: "viewer", args: {} },
        new AbortController().signal,
      ),
    ).rejects.toThrow("Project not found");
  });

  it("refuses options", async () => {
    await expect(
      dispatchRpc(
        "project-1",
        { type: "rpc", id: 4, method: "viewer", args: { anyone: true } },
        new AbortController().signal,
      ),
    ).rejects.toBeInstanceOf(AppRequestValidationError);
    expect(apiFetch).not.toHaveBeenCalled();
  });
});
