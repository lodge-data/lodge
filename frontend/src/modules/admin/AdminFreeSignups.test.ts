import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("@/api/client", () => ({ apiFetch }));

import {
  acceptFreeSignup,
  listSignupReferrals,
  listVerifiedFreeSignups,
} from "./freeSignupApi";

describe("AdminFreeSignups API", () => {
  beforeEach(() => {
    apiFetch.mockReset();
  });

  it("loads mailbox-verified requests, with or without a pending card step", async () => {
    apiFetch.mockResolvedValueOnce([]);

    await listVerifiedFreeSignups();

    expect(apiFetch).toHaveBeenCalledWith(
      "/admin/self-serve-signups?status=verified&status=card_pending",
    );
  });

  it("accepts one request through the system-admin endpoint", async () => {
    apiFetch.mockResolvedValueOnce({ signup: { status: "provisioned" } });

    await acceptFreeSignup("signup-1");

    expect(apiFetch).toHaveBeenCalledWith(
      "/admin/self-serve-signups/signup-1/accept",
      { method: "POST" },
    );
  });

  it("loads signup counts per referring app from the system-admin endpoint", async () => {
    apiFetch.mockResolvedValueOnce([]);

    await listSignupReferrals();

    expect(apiFetch).toHaveBeenCalledWith("/admin/self-serve-signups/referrals");
  });
});
