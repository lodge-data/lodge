import { afterEach, describe, expect, it, vi } from "vitest";

const sonner = vi.hoisted(() => ({ toast: { error: vi.fn() } }));
vi.mock("sonner", () => sonner);

const { ApiRequestError, apiErrorCode, handleResponse } =
  await import("./response");
const { OPEN_UPGRADE_EVENT, openUpgrade, parseFreeLimitRefusal } =
  await import("./planRefusal");

function refusal(status: number, detail: unknown): Response {
  return new Response(JSON.stringify({ detail }), { status });
}

afterEach(() => vi.clearAllMocks());

describe("plan refusals", () => {
  it.each([
    "user_limit_reached",
    "project_limit_reached",
    "plan_feature_unavailable",
  ])("announce %s once with Upgrade, and still reject", async (code) => {
    const detail = {
      code,
      message:
        "This organization's Starter plan includes 3 projects and it has 3.",
      billing_url: "/admin/billing-usage",
    };

    const failure = handleResponse(refusal(402, detail));

    await expect(failure).rejects.toBeInstanceOf(ApiRequestError);
    await failure.catch((error: unknown) => {
      expect(apiErrorCode(error)).toBe(code);
    });
    expect(sonner.toast.error).toHaveBeenCalledTimes(1);
    const [message, options] = sonner.toast.error.mock.calls[0];
    expect(message).toBe(detail.message);
    expect(options.id).toBe(code);
    expect(options.action.label).toBe("Upgrade");
    vi.stubGlobal("window", unanswered());
    options.action.onClick();
    expect(assign).toHaveBeenLastCalledWith("/admin/billing-usage");
    vi.unstubAllGlobals();
  });

  it("stays quiet for other payment refusals and for plain 403 caps", async () => {
    await expect(
      handleResponse(
        refusal(402, { code: "billing_restricted", message: "Read-only" }),
      ),
    ).rejects.toBeInstanceOf(ApiRequestError);
    await expect(
      handleResponse(
        refusal(
          403,
          "This organization is limited to 5 users, and 5 are already in use. A Lodge administrator can raise the limit.",
        ),
      ),
    ).rejects.toBeInstanceOf(ApiRequestError);
    expect(sonner.toast.error).not.toHaveBeenCalled();
  });
});

/** A window where nothing answers the upgrade event: no shell is mounted,
 *  or this person cannot change the plan. */
const assign = vi.fn();
function unanswered() {
  return { location: { assign }, dispatchEvent: vi.fn(() => true) };
}

describe("openUpgrade", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("opens the picker in place when the shell answers, without leaving the page", () => {
    const dispatchEvent = vi.fn((event: Event) => {
      event.preventDefault();
      return !event.defaultPrevented;
    });
    vi.stubGlobal("window", { location: { assign }, dispatchEvent });

    openUpgrade();

    expect(dispatchEvent).toHaveBeenCalledTimes(1);
    const event = dispatchEvent.mock.calls[0][0] as Event;
    expect(event.type).toBe(OPEN_UPGRADE_EVENT);
    expect(event.cancelable).toBe(true);
    expect(assign).not.toHaveBeenCalled();
  });

  it("goes to Billing & Usage, or the given page, when nothing answers", () => {
    vi.stubGlobal("window", unanswered());
    openUpgrade();
    expect(assign).toHaveBeenLastCalledWith("/admin/billing-usage");
    openUpgrade("/admin/billing-usage?from=limit");
    expect(assign).toHaveBeenLastCalledWith("/admin/billing-usage?from=limit");
  });
});

describe("free plan limits", () => {
  function lastToast() {
    expect(sonner.toast.error).toHaveBeenCalledTimes(1);
    const [message, options] = sonner.toast.error.mock.calls[0];
    return { message, options };
  }

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("offers Upgrade and Use your own AI key when the free AI allowance is used", async () => {
    vi.stubGlobal("window", unanswered());
    const detail = {
      code: "free_limit_reached",
      resource: "ai",
      message:
        "Your free workspace used this month's AI. Connect your own AI key or upgrade to keep going.",
      billing_url: "/admin/billing-usage",
      ai_settings_url: "/admin/ai",
    };

    const failure = handleResponse(refusal(402, detail));

    await expect(failure).rejects.toBeInstanceOf(ApiRequestError);
    await failure.catch((error: unknown) => {
      expect(apiErrorCode(error)).toBe("free_limit_reached");
    });
    const { message, options } = lastToast();
    expect(message).toBe(detail.message);
    expect(options.id).toBe("free_limit_reached:ai");
    expect(options.action.label).toBe("Upgrade");
    expect(options.cancel.label).toBe("Use your own AI key");
    options.action.onClick();
    expect(assign).toHaveBeenLastCalledWith("/admin/billing-usage");
    options.cancel.onClick();
    expect(assign).toHaveBeenLastCalledWith("/admin/ai");
  });

  it("offers only Upgrade for an allowance an AI key cannot raise", async () => {
    vi.stubGlobal("window", unanswered());
    await expect(
      handleResponse(
        refusal(402, {
          code: "free_limit_reached",
          resource: "storage",
          message:
            "Your free workspace is out of file storage. Upgrade to add more.",
          billing_url: "/admin/billing-usage",
        }),
      ),
    ).rejects.toBeInstanceOf(ApiRequestError);
    const { message, options } = lastToast();
    expect(message).toBe(
      "Your free workspace is out of file storage. Upgrade to add more.",
    );
    expect(options.id).toBe("free_limit_reached:storage");
    expect(options.action.label).toBe("Upgrade");
    expect(options.cancel).toBeUndefined();
    options.action.onClick();
    expect(assign).toHaveBeenLastCalledWith("/admin/billing-usage");
  });

  it("announces a limit reached during the Growth trial the same way", async () => {
    vi.stubGlobal("window", unanswered());
    const detail = {
      code: "free_limit_reached",
      resource: "compute",
      plan: "growth",
      message:
        "Your workspace used this month's computing time. Upgrade to keep going, or wait for next month's allowance.",
      billing_url: "/admin/billing-usage",
    };
    await expect(handleResponse(refusal(402, detail))).rejects.toBeInstanceOf(
      ApiRequestError,
    );
    const { message, options } = lastToast();
    expect(message).toBe(detail.message);
    expect(options.id).toBe("free_limit_reached:compute");
    expect(options.action.label).toBe("Upgrade");
    expect(options.cancel).toBeUndefined();
    options.action.onClick();
    expect(assign).toHaveBeenLastCalledWith("/admin/billing-usage");
  });

  it("never follows a link off this site", () => {
    expect(
      parseFreeLimitRefusal({
        resource: "ai",
        billing_url: "https://evil.example/pay",
        ai_settings_url: "//evil.example/ai",
      }),
    ).toEqual({
      resource: "ai",
      billingUrl: "/admin/billing-usage",
      aiSettingsUrl: "/admin/ai",
    });
    expect(parseFreeLimitRefusal(null)).toEqual({
      resource: "",
      billingUrl: "/admin/billing-usage",
      aiSettingsUrl: null,
    });
  });

  it("stays quiet when a free limit arrives with another status", async () => {
    await expect(
      handleResponse(
        refusal(403, { code: "free_limit_reached", message: "x" }),
      ),
    ).rejects.toBeInstanceOf(ApiRequestError);
    expect(sonner.toast.error).not.toHaveBeenCalled();
  });
});
