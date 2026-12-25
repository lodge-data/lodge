import { afterEach, describe, expect, it, vi } from "vitest";

const sonner = vi.hoisted(() => ({ toast: { error: vi.fn() } }));
vi.mock("sonner", () => sonner);

const { ApiRequestError, handleResponse } = await import("./response");

function refusal(status: number, detail: unknown): Response {
  return new Response(JSON.stringify({ detail }), { status });
}

afterEach(() => vi.clearAllMocks());

describe("AI the workspace has not connected", () => {
  it("announces one toast that opens AI settings, and still rejects the call", async () => {
    const detail = {
      code: "ai_not_configured",
      message: "Connect your own embedding provider in AI settings to use this feature.",
      capability: "embedding",
      settings_path: "/admin/ai",
    };

    await expect(handleResponse(refusal(409, detail))).rejects.toBeInstanceOf(ApiRequestError);

    expect(sonner.toast.error).toHaveBeenCalledTimes(1);
    const [message, options] = sonner.toast.error.mock.calls[0];
    expect(message).toBe(detail.message);
    expect(options.id).toBe("ai_not_configured");
    expect(options.action.label).toBe("Open AI settings");
  });

  it("stays quiet for other conflicts", async () => {
    await expect(handleResponse(refusal(409, { code: "stale_revision", message: "Reload" })))
      .rejects.toBeInstanceOf(ApiRequestError);
    await expect(handleResponse(refusal(400, { code: "ai_not_configured", message: "x" })))
      .rejects.toBeInstanceOf(ApiRequestError);
    expect(sonner.toast.error).not.toHaveBeenCalled();
  });
});
