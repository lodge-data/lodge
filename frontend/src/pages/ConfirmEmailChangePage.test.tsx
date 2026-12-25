// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiRequestError } from "@/api/response";

(
  globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;

const controls = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  logout: vi.fn(),
  refreshSession: vi.fn(),
  user: null as { email: string } | null,
}));
vi.mock("@/api/client", () => ({
  apiFetch: controls.apiFetch,
  refreshSession: controls.refreshSession,
}));
vi.mock("@/components/Brand", () => ({ Brand: () => null }));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: controls.user, logout: controls.logout }),
}));

import { ConfirmEmailChangePage } from "./ConfirmEmailChangePage";

let root: Root | null = null;
let container: HTMLDivElement | null = null;

async function render(path: string) {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root!.render(
      <MemoryRouter initialEntries={[path]}>
        <ConfirmEmailChangePage />
      </MemoryRouter>,
    );
  });
  return container;
}

function refusal(status: number, code: string): ApiRequestError {
  return new ApiRequestError({
    status,
    message: code,
    detail: code,
    rawDetail: { code, message: code },
  });
}

beforeEach(() => {
  controls.apiFetch.mockReset();
  controls.logout.mockReset();
  controls.refreshSession.mockReset();
  controls.user = null;
});

afterEach(() => {
  act(() => root?.unmount());
  container?.remove();
  root = null;
  container = null;
});

describe("ConfirmEmailChangePage", () => {
  it("confirms the token once and signs this browser out when its session was revoked", async () => {
    controls.user = { email: "dana@old.example" };
    controls.apiFetch.mockResolvedValueOnce({ email: "dana@new.example" });
    controls.refreshSession.mockResolvedValueOnce("refused");

    const view = await render("/confirm-email#token=abc123");

    expect(controls.apiFetch).toHaveBeenCalledTimes(1);
    expect(controls.apiFetch).toHaveBeenCalledWith(
      "/auth/email-change/confirm",
      { method: "POST", body: JSON.stringify({ token: "abc123" }) },
    );
    expect(controls.logout).toHaveBeenCalledTimes(1);
    expect(view.textContent).toContain("Your login email changed");
    expect(view.textContent).toContain("dana@new.example");
  });

  it("keeps a different account signed in when the link opens in its browser", async () => {
    controls.user = { email: "admin@harbor.example" };
    controls.apiFetch.mockResolvedValueOnce({ email: "dana@new.example" });
    controls.refreshSession.mockResolvedValueOnce("refreshed");

    const view = await render("/confirm-email#token=abc123");

    expect(controls.refreshSession).toHaveBeenCalledTimes(1);
    expect(controls.logout).not.toHaveBeenCalled();
    expect(view.textContent).toContain("Your login email changed");
  });

  it.each([
    [410, "expired", "This link has expired"],
    [409, "used", "This link was already used"],
    [409, "withdrawn", "This change was cancelled"],
    [409, "taken", "This address is already in use"],
    [404, "invalid", "This link is not valid"],
  ])("explains a %s %s link", async (status, code, title) => {
    controls.apiFetch.mockRejectedValueOnce(refusal(status, code));

    const view = await render("/confirm-email#token=abc123");

    expect(view.textContent).toContain(title);
    expect(view.textContent).toContain("Sign in");
  });

  it("treats a link without a token as invalid without calling the server", async () => {
    const view = await render("/confirm-email");

    expect(controls.apiFetch).not.toHaveBeenCalled();
    expect(view.textContent).toContain("This link is not valid");
  });
});
