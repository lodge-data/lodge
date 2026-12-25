import { describe, expect, it, vi } from "vitest";
import { ApiRequestError } from "@/api/client";
import {
  AppIdeReadinessTimeoutError,
  pollAppIdeSessionReady,
} from "./appIdeReadiness";

const status = (ready: boolean) => ({
  id: "session-1",
  status: "active",
  sync_status: "materialized",
  expires_at: "2030-01-01T00:00:00Z",
  workspace_revision: 1,
  ready,
});

describe("app IDE readiness polling", () => {
  it("returns only after the extension readiness marker is visible", async () => {
    const read = vi.fn()
      .mockResolvedValueOnce(status(false))
      .mockResolvedValueOnce(status(true));
    const wait = vi.fn(async () => undefined);

    await expect(
      pollAppIdeSessionReady({
        read,
        signal: new AbortController().signal,
        attempts: 3,
        wait,
      }),
    ).resolves.toMatchObject({ ready: true });
    expect(read).toHaveBeenCalledTimes(2);
    expect(wait).toHaveBeenCalledTimes(1);
  });

  it("bounds transient not-ready and transport failures without replacing the session", async () => {
    const read = vi.fn()
      .mockRejectedValueOnce(new Error("gateway starting"))
      .mockResolvedValue(status(false));

    await expect(
      pollAppIdeSessionReady({
        read,
        signal: new AbortController().signal,
        attempts: 3,
        wait: async () => undefined,
      }),
    ).rejects.toBeInstanceOf(AppIdeReadinessTimeoutError);
    expect(read).toHaveBeenCalledTimes(3);
  });

  it("aborts a hung status request at the overall timeout", async () => {
    const read = vi.fn((signal: AbortSignal) =>
      new Promise<ReturnType<typeof status>>((_resolve, reject) => {
        signal.addEventListener(
          "abort",
          () => reject(new DOMException("timed out", "AbortError")),
          { once: true },
        );
      }),
    );
    await expect(
      pollAppIdeSessionReady({
        read,
        signal: new AbortController().signal,
        timeoutMs: 5,
      }),
    ).rejects.toBeInstanceOf(AppIdeReadinessTimeoutError);
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("fails immediately for a missing session", async () => {
    const missing = new ApiRequestError({
      status: 404,
      message: "App IDE session not found",
      rawDetail: {
        code: "app_ide_session_missing",
        message: "App IDE session not found",
      },
    });
    const read = vi.fn().mockRejectedValue(missing);
    await expect(
      pollAppIdeSessionReady({
        read,
        signal: new AbortController().signal,
        wait: async () => undefined,
      }),
    ).rejects.toBe(missing);
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("fails immediately for non-transient API errors", async () => {
    const forbidden = new ApiRequestError({
      status: 403,
      message: "Forbidden",
    });
    const read = vi.fn().mockRejectedValue(forbidden);
    await expect(
      pollAppIdeSessionReady({
        read,
        signal: new AbortController().signal,
        wait: async () => undefined,
      }),
    ).rejects.toBe(forbidden);
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("aborts polling cleanup without another read", async () => {
    const controller = new AbortController();
    const read = vi.fn().mockResolvedValue(status(false));
    const wait = vi.fn(async (_milliseconds: number, signal: AbortSignal) => {
      controller.abort();
      if (signal.aborted) throw new DOMException("cancelled", "AbortError");
    });

    await expect(
      pollAppIdeSessionReady({
        read,
        signal: controller.signal,
        attempts: 3,
        wait,
      }),
    ).rejects.toMatchObject({ name: "AbortError" });
    expect(read).toHaveBeenCalledTimes(1);
  });
});
