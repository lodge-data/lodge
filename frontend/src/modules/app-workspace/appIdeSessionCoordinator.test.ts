import { describe, expect, it, vi } from "vitest";
import {
  AppIdeSessionCoordinator,
  saveActiveAppIdeSession,
} from "./appIdeSessionCoordinator";

const session = (id: string) => ({
  id,
  launch_url: `https://ide.example.test/sessions/${id}/#token`,
  expires_at: "2030-01-01T00:00:00Z",
  workspace_revision: 1,
});

describe("AppIdeSessionCoordinator", () => {
  it("awaits closing the active session before creating its replacement", async () => {
    const order: string[] = [];
    let releaseClose!: () => void;
    const closeGate = new Promise<void>((resolve) => {
      releaseClose = resolve;
    });
    let created = 0;
    const coordinator = new AppIdeSessionCoordinator(
      vi.fn(async () => {
        created += 1;
        order.push(`create-${created}`);
        return session(`session-${created}`);
      }),
      vi.fn(async () => {
        order.push("close-start");
        await closeGate;
        order.push("close-finished");
      }),
    );

    await coordinator.replace("workspace-1");
    const replacement = coordinator.replace("workspace-1");
    await Promise.resolve();
    expect(order).toEqual(["create-1", "close-start"]);

    releaseClose();
    await replacement;
    expect(order).toEqual([
      "create-1",
      "close-start",
      "close-finished",
      "create-2",
    ]);
  });

  it("closes an obsolete in-flight session instead of publishing it", async () => {
    let releaseCreate!: (value: ReturnType<typeof session>) => void;
    const pendingCreate = new Promise<ReturnType<typeof session>>((resolve) => {
      releaseCreate = resolve;
    });
    let markCreateStarted!: () => void;
    const createStarted = new Promise<void>((resolve) => {
      markCreateStarted = resolve;
    });
    const close = vi.fn(async () => undefined);
    const coordinator = new AppIdeSessionCoordinator(
      vi.fn(() => {
        markCreateStarted();
        return pendingCreate;
      }),
      close,
    );

    const opening = coordinator.replace("workspace-1");
    await createStarted;
    const stopping = coordinator.stop();
    releaseCreate(session("obsolete"));

    await expect(opening).resolves.toBeNull();
    await stopping;
    expect(close).toHaveBeenCalledWith("workspace-1", "obsolete");
  });

  it("keeps saves bound to the requested workspace after branch copy-on-write", async () => {
    const active = {
      workspaceId: "requested-main-id",
      session: session("session-1"),
    };
    const save = vi.fn(async () => ({ id: "physical-branch-copy-id" }));

    const firstSnapshot = await saveActiveAppIdeSession(active, save);
    expect(firstSnapshot.id).toBe("physical-branch-copy-id");
    await saveActiveAppIdeSession(active, save);

    expect(save).toHaveBeenNthCalledWith(
      1,
      "requested-main-id",
      "session-1",
    );
    expect(save).toHaveBeenNthCalledWith(
      2,
      "requested-main-id",
      "session-1",
    );
  });
});
