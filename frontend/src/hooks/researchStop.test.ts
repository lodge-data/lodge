import { describe, expect, it, vi } from "vitest";

import {
  confirmResearchRunStopped,
  ResearchStopDelayedError,
} from "./researchStop";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("confirmResearchRunStopped", () => {
  it("requests cancellation and waits until the backend is inactive", async () => {
    const fetchImpl = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ cancelled: true }))
      .mockResolvedValueOnce(jsonResponse({ active: true }))
      .mockResolvedValueOnce(jsonResponse({ active: false }));
    const wait = vi.fn().mockResolvedValue(undefined);

    await confirmResearchRunStopped("conversation-1", { fetchImpl, wait });

    expect(fetchImpl).toHaveBeenNthCalledWith(
      1,
      "/api/research/stream/conversation-1/cancel",
      { method: "POST", credentials: "include" },
    );
    expect(fetchImpl).toHaveBeenLastCalledWith(
      "/api/research/stream/conversation-1/active",
      { credentials: "include" },
    );
    expect(wait).toHaveBeenCalledWith(250);
  });

  it("reports a rejected cancellation instead of pretending the run stopped", async () => {
    const fetchImpl = vi
      .fn<typeof fetch>()
      .mockResolvedValue(jsonResponse({}, 503));

    await expect(
      confirmResearchRunStopped("conversation-1", { fetchImpl }),
    ).rejects.toThrow("Stop request failed (503)");
  });

  it("distinguishes a durable but delayed stop from a rejected request", async () => {
    let now = 0;
    const fetchImpl = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ cancelled: true }))
      .mockImplementation(async () => jsonResponse({ active: true }));
    const wait = vi.fn().mockImplementation(async (milliseconds: number) => {
      now += milliseconds;
    });

    await expect(
      confirmResearchRunStopped("conversation-1", {
        fetchImpl,
        wait,
        now: () => now,
      }),
    ).rejects.toBeInstanceOf(ResearchStopDelayedError);
  });
});
