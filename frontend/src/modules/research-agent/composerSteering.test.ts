import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetchMock = vi.fn();
vi.mock("@/api/client", () => ({
  apiFetch: (...args: unknown[]) => apiFetchMock(...args),
}));

import { submitPromptDuringRun } from "./composerSteering";

describe("submitPromptDuringRun", () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
  });

  it("routes a text-only mid-run submit to the steering endpoint", async () => {
    apiFetchMock.mockResolvedValue({
      status: "queued",
      message_id: "msg-1",
      created_at: "2026-06-10T00:00:00+00:00",
    });
    const onSteered = vi.fn();
    const enqueueLocally = vi.fn();

    const outcome = await submitPromptDuringRun({
      conversationId: "conv-1",
      text: "Only code the first two documents.",
      textOnly: true,
      onSteered,
      enqueueLocally,
    });

    expect(outcome).toBe("steered");
    expect(apiFetchMock).toHaveBeenCalledTimes(1);
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/research/conversations/conv-1/steer",
      {
        method: "POST",
        body: JSON.stringify({ text: "Only code the first two documents." }),
      },
    );
    expect(onSteered).toHaveBeenCalledWith("Only code the first two documents.");
    expect(enqueueLocally).not.toHaveBeenCalled();
  });

  it("falls back to the local queue when the run just ended (steer 404s)", async () => {
    apiFetchMock.mockRejectedValue(
      Object.assign(new Error("No active run for this conversation"), {
        status: 404,
      }),
    );
    const onSteered = vi.fn();
    const enqueueLocally = vi.fn();

    const outcome = await submitPromptDuringRun({
      conversationId: "conv-1",
      text: "Too late to steer.",
      textOnly: true,
      onSteered,
      enqueueLocally,
    });

    // The caller's queue drain effect resubmits the prompt as a normal
    // turn once isStreaming flips false.
    expect(outcome).toBe("queued");
    expect(enqueueLocally).toHaveBeenCalledTimes(1);
    expect(onSteered).not.toHaveBeenCalled();
  });

  it("falls back to the local queue on network failure", async () => {
    apiFetchMock.mockRejectedValue(new Error("Failed to fetch"));
    const onSteered = vi.fn();
    const enqueueLocally = vi.fn();

    const outcome = await submitPromptDuringRun({
      conversationId: "conv-1",
      text: "Are you there?",
      textOnly: true,
      onSteered,
      enqueueLocally,
    });

    expect(outcome).toBe("queued");
    expect(enqueueLocally).toHaveBeenCalledTimes(1);
    expect(onSteered).not.toHaveBeenCalled();
  });

  it("queues locally without calling steer when attachments are present", async () => {
    const onSteered = vi.fn();
    const enqueueLocally = vi.fn();

    const outcome = await submitPromptDuringRun({
      conversationId: "conv-1",
      text: "Use the attached file.",
      textOnly: false,
      onSteered,
      enqueueLocally,
    });

    expect(outcome).toBe("queued");
    expect(apiFetchMock).not.toHaveBeenCalled();
    expect(enqueueLocally).toHaveBeenCalledTimes(1);
    expect(onSteered).not.toHaveBeenCalled();
  });
});
