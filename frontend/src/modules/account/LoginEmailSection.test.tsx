// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EmailChangeStatus } from "./emailChangeApi";

(
  globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { LoginEmailSection } from "./LoginEmailSection";

let root: Root | null = null;
let container: HTMLDivElement | null = null;
let currentLocation = "";

function LocationProbe() {
  const location = useLocation();
  currentLocation = `${location.pathname}${location.search}${location.hash}`;
  return null;
}

function status(overrides: Partial<EmailChangeStatus> = {}): EmailChangeStatus {
  return {
    email: "dana@old.example",
    reauth_method: "password",
    refusal: null,
    pending: null,
    ...overrides,
  };
}

async function render(path = "/settings/account") {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root!.render(
      <MemoryRouter initialEntries={[path]}>
        <LoginEmailSection />
        <LocationProbe />
      </MemoryRouter>,
    );
  });
  return container;
}

function type(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )!.set!;
  act(() => {
    setter.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

function button(view: HTMLElement, label: string): HTMLButtonElement {
  const found = Array.from(view.querySelectorAll("button")).find((element) =>
    element.textContent?.includes(label),
  );
  if (!found) throw new Error(`No button labelled ${label}`);
  return found;
}

beforeEach(() => {
  apiFetch.mockReset();
});

afterEach(() => {
  act(() => root?.unmount());
  container?.remove();
  root = null;
  container = null;
});

describe("LoginEmailSection", () => {
  it("sends the new address with the current password and shows it pending", async () => {
    const pending = status({
      pending: {
        new_email: "dana@new.example",
        expires_at: "2026-12-14T18:00:00Z",
        requested_by_administrator: false,
      },
    });
    apiFetch.mockResolvedValueOnce(status()).mockResolvedValueOnce(pending);
    const view = await render();

    expect(view.textContent).toContain("dana@old.example");
    type(view.querySelector('input[type="email"]')!, "dana@new.example");
    type(view.querySelector('input[type="password"]')!, "secret-password");
    await act(async () => button(view, "Send link").click());

    expect(apiFetch).toHaveBeenLastCalledWith("/auth/email-change", {
      method: "POST",
      body: JSON.stringify({
        new_email: "dana@new.example",
        current_password: "secret-password",
      }),
    });
    expect(
      view.querySelector('[data-testid="login-email-pending"]')?.textContent,
    ).toContain("dana@new.example");
  });

  it("asks a Google-only account to sign in again before showing the form", async () => {
    apiFetch.mockResolvedValueOnce(status({ reauth_method: "google" }));
    const view = await render();

    expect(button(view, "Confirm with Google")).toBeTruthy();
    expect(view.querySelector('input[type="email"]')).toBeNull();
  });

  it("refreshes the session before sending the person to Google", async () => {
    const assign = vi.fn();
    const original = window.location;
    Object.defineProperty(window, "location", {
      configurable: true,
      value: { ...original, assign },
    });
    try {
      apiFetch
        .mockResolvedValueOnce(status({ reauth_method: "google" }))
        .mockResolvedValueOnce(status({ reauth_method: "google" }));
      const view = await render();

      await act(async () => button(view, "Confirm with Google").click());

      expect(apiFetch).toHaveBeenLastCalledWith("/auth/email-change");
      expect(assign).toHaveBeenCalledWith(
        "/api/auth/google/authorize?intent=reauth",
      );
    } finally {
      Object.defineProperty(window, "location", {
        configurable: true,
        value: original,
      });
    }
  });

  it("explains a Google sign-in that came back as a different account", async () => {
    apiFetch.mockResolvedValueOnce(status({ reauth_method: "google" }));
    const view = await render(
      "/settings/account?reauth_error=google_reauth_mismatch",
    );

    expect(currentLocation).toBe("/settings/account");
    expect(view.querySelector('[role="alert"]')?.textContent).toContain(
      "That Google account is not the one signed in to Lodge here.",
    );
  });

  it("spends the proof a fresh sign-in returned with and clears it from the address", async () => {
    apiFetch
      .mockResolvedValueOnce(status({ reauth_method: "microsoft" }))
      .mockResolvedValueOnce(status({ reauth_method: "microsoft" }));
    const view = await render("/settings/account#reauth=proof-token");

    expect(currentLocation).toBe("/settings/account");
    type(view.querySelector('input[type="email"]')!, "dana@new.example");
    await act(async () => button(view, "Send link").click());

    expect(apiFetch).toHaveBeenLastCalledWith("/auth/email-change", {
      method: "POST",
      body: JSON.stringify({
        new_email: "dana@new.example",
        reauth_token: "proof-token",
      }),
    });
  });

  it("cancels a pending change an administrator started", async () => {
    apiFetch
      .mockResolvedValueOnce(
        status({
          pending: {
            new_email: "dana@new.example",
            expires_at: "2026-12-14T18:00:00Z",
            requested_by_administrator: true,
          },
        }),
      )
      .mockResolvedValueOnce(undefined)
      .mockResolvedValueOnce(status());
    const view = await render();

    expect(view.textContent).toContain("An administrator asked");
    await act(async () => button(view, "Cancel change").click());

    expect(apiFetch).toHaveBeenCalledWith("/auth/email-change", {
      method: "DELETE",
    });
    expect(
      view.querySelector('[data-testid="login-email-pending"]'),
    ).toBeNull();
  });

  it("explains a single sign-on account instead of offering a form", async () => {
    apiFetch.mockResolvedValueOnce(
      status({
        reauth_method: null,
        refusal:
          "This account's email comes from your organization's single sign-on.",
      }),
    );
    const view = await render();

    expect(view.textContent).toContain("single sign-on");
    expect(view.querySelector("form")).toBeNull();
  });
});
