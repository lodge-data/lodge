// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

(
  globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { TwoFactorSection } from "./TwoFactorSection";

let root: Root | null = null;
let container: HTMLDivElement | null = null;

async function render() {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root!.render(<TwoFactorSection />);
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

describe("TwoFactorSection", () => {
  it("starts enrollment, displays QR and recovery codes, and confirms TOTP", async () => {
    apiFetch
      .mockResolvedValueOnce({
        enrolled: false,
        confirmed: false,
        last_used_at: null,
        recovery_codes_remaining: 0,
      })
      .mockResolvedValueOnce({
        secret: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
        provisioning_uri:
          "otpauth://totp/lodge.test:mark%40joinlodge.com?secret=JBSWY3DPEHPK3PXP",
        qr_svg_data_url: "data:image/svg+xml;utf8,<svg/>",
        recovery_codes: ["CODE111111", "CODE222222"],
      })
      .mockResolvedValueOnce(undefined)
      .mockResolvedValueOnce({
        enrolled: true,
        confirmed: true,
        last_used_at: null,
        recovery_codes_remaining: 10,
      });

    const view = await render();
    await act(async () => {
      button(view, "Set up two-factor authentication").click();
    });

    expect(view.querySelector('img[src^="data:image/svg+xml"]')).not.toBeNull();
    expect(view.textContent).toContain("JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP");
    expect(view.textContent).toContain("CODE111111");

    const codeInput = view.querySelector(
      "#mfa-confirm-code",
    ) as HTMLInputElement;
    type(codeInput, "654321");

    await act(async () => {
      view
        .querySelector("form")!
        .dispatchEvent(
          new Event("submit", { bubbles: true, cancelable: true }),
        );
    });

    expect(apiFetch).toHaveBeenCalledWith("/auth/mfa/confirm", {
      method: "POST",
      body: JSON.stringify({ code: "654321" }),
    });
    expect(view.textContent).toContain("Authenticator app active");
    expect(view.textContent).toContain("10 recovery codes remaining");
  });

  it("turns off active MFA after verifying password and code", async () => {
    apiFetch
      .mockResolvedValueOnce({
        enrolled: true,
        confirmed: true,
        last_used_at: "2026-12-27T18:00:00Z",
        recovery_codes_remaining: 8,
      })
      .mockResolvedValueOnce(undefined)
      .mockResolvedValueOnce({
        enrolled: false,
        confirmed: false,
        last_used_at: null,
        recovery_codes_remaining: 0,
      });

    const view = await render();
    expect(view.textContent).toContain("Authenticator app active");

    await act(async () => {
      button(view, "Turn off").click();
    });

    const passwordInput = view.querySelector(
      'input[aria-label="Current password"]',
    ) as HTMLInputElement;
    const codeInput = view.querySelector(
      'input[aria-label="6-digit or recovery code"]',
    ) as HTMLInputElement;
    type(passwordInput, "StrongPass12!");
    type(codeInput, "123456");

    await act(async () => {
      view
        .querySelector("form")!
        .dispatchEvent(
          new Event("submit", { bubbles: true, cancelable: true }),
        );
    });

    expect(apiFetch).toHaveBeenCalledWith("/auth/mfa", {
      method: "DELETE",
      body: JSON.stringify({ password: "StrongPass12!", code: "123456" }),
    });
    expect(view.textContent).toContain("Set up two-factor authentication");
  });
});
