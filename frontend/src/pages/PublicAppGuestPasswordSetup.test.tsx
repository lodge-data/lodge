// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { CredentialStatus } from "@/modules/app-workspace/publicGuestPassword";
import { GuestPasswordSetup, type SetupIntent } from "./PublicAppGuestPasswordSetup";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const LINK = `pub_${"c".repeat(40)}`;
const SESSION = `lgs_${"s".repeat(43)}`;
const NOW = Date.parse("2026-11-16T12:00:00Z");
const QR = `data:image/svg+xml;charset=utf-8,${encodeURIComponent("<svg xmlns='http://www.w3.org/2000/svg'/>")}`;
const CODES = Array.from({ length: 10 }, (_, index) => `CODE${index}ABCDE`);

let root: Root | null = null;
let container: HTMLDivElement | null = null;

afterEach(() => {
  act(() => root?.unmount());
  container?.remove();
  root = null;
  container = null;
  vi.unstubAllGlobals();
});

function memoryStorage() {
  const items = new Map<string, string>();
  return {
    items,
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => void items.set(key, value),
    removeItem: (key: string) => void items.delete(key),
  };
}

function render(intent: SetupIntent, status: CredentialStatus) {
  const keep = memoryStorage();
  const onClose = vi.fn();
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  act(() =>
    root!.render(
      <GuestPasswordSetup
        link={LINK}
        credential={SESSION}
        status={status}
        intent={intent}
        env={{ keep, now: () => NOW }}
        onClose={onClose}
      />,
    ),
  );
  return { keep, onClose, view: container };
}

function button(view: HTMLElement, label: string): HTMLButtonElement {
  const found = [...view.querySelectorAll("button")].find((b) => b.textContent === label);
  if (!found) throw new Error(`no button "${label}"`);
  return found;
}

const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;

function type(view: HTMLElement, selector: string, value: string) {
  const input = view.querySelector<HTMLInputElement>(selector);
  if (!input) throw new Error(`no input ${selector}`);
  act(() => {
    setValue.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

async function click(view: HTMLElement, label: string) {
  await act(async () => {
    button(view, label).click();
  });
}

describe("a guest's password setup", () => {
  it("offers a password once and remembers Not now", async () => {
    const { view, keep, onClose } = render("offer", { passwordSet: false, canReset: true });

    expect(view.querySelector('[role="dialog"]')?.textContent).toContain(
      "Sign in faster next time",
    );
    await click(view, "Not now");

    expect(onClose).toHaveBeenCalledWith(false);
    expect(keep.items.get(`lodge.public-app-guest-password-offer:${LINK}`)).toBe(String(NOW));
  });

  it("sets a password, shows the authenticator and recovery codes once, then confirms with a code", async () => {
    const fetchImpl = vi.fn(async (url: string) =>
      url.endsWith("/credentials/confirm")
        ? Response.json({ kind: "set", sessions_ended: 0 })
        : Response.json({
            kind: "set",
            expires_at: "2026-11-16T12:15:00Z",
            authenticator: {
              secret: "JBSWY3DPEHPK3PXP",
              provisioning_uri: "otpauth://totp/App:ada%40example.com?secret=JBSWY3DPEHPK3PXP",
              qr_svg_data_url: QR,
            },
            recovery_codes: CODES,
          }),
    );
    vi.stubGlobal("fetch", fetchImpl);
    const { view, keep, onClose } = render("offer", { passwordSet: false, canReset: true });
    await click(view, "Set a password");

    type(view, "#guest-new-password", "correct horse battery");
    type(view, "#guest-repeat-password", "correct horse batterY");
    await click(view, "Continue");
    expect(view.querySelector('[role="alert"]')?.textContent).toBe(
      "The two passwords do not match.",
    );
    expect(fetchImpl).not.toHaveBeenCalled();
    type(view, "#guest-repeat-password", "correct horse battery");
    await click(view, "Continue");

    expect(fetchImpl).toHaveBeenCalledWith(
      `/api/public-apps/${LINK}/guest/credentials`,
      expect.objectContaining({
        method: "POST",
        credentials: "omit",
        body: JSON.stringify({ password: "correct horse battery" }),
        headers: expect.objectContaining({ Authorization: `Bearer ${SESSION}` }),
      }),
    );
    expect(view.querySelector("img")?.getAttribute("src")).toBe(QR);
    expect(view.textContent).toContain("JBSWY3DPEHPK3PXP");
    for (const code of CODES) expect(view.textContent).toContain(code);
    expect(view.querySelector('a[href^="otpauth://"]')).not.toBeNull();

    type(view, "#guest-setup-code", "123456");
    await click(view, "Turn on password sign-in");

    expect(view.textContent).toContain("Your password and authenticator are set.");
    // Neither the password nor the key is kept in the browser.
    expect(keep.items.size).toBe(0);
    await click(view, "Done");
    expect(onClose).toHaveBeenCalledWith(true);
  });

  it("asks for the current password to change it and keeps the authenticator", async () => {
    const fetchImpl = vi.fn(async (url: string) =>
      url.endsWith("/credentials/confirm")
        ? Response.json({ kind: "changed", sessions_ended: 2 })
        : Response.json({
            kind: "changed",
            expires_at: "2026-11-16T12:15:00Z",
            authenticator: null,
            recovery_codes: null,
          }),
    );
    vi.stubGlobal("fetch", fetchImpl);
    const { view } = render("manage", { passwordSet: true, canReset: false });

    type(view, "#guest-current-password", "correct horse battery");
    type(view, "#guest-new-password", "another long passphrase");
    type(view, "#guest-repeat-password", "another long passphrase");
    await click(view, "Continue");

    expect(fetchImpl).toHaveBeenCalledWith(
      `/api/public-apps/${LINK}/guest/credentials`,
      expect.objectContaining({
        body: JSON.stringify({
          password: "another long passphrase",
          current_password: "correct horse battery",
        }),
      }),
    );
    expect(view.textContent).toContain("Your authenticator app stays the same.");
    expect(view.querySelector("img")).toBeNull();
    type(view, "#guest-setup-code", "123456");
    await click(view, "Turn on password sign-in");
    expect(view.textContent).toContain("Your password is changed.");
    expect(view.textContent).toContain("You were signed out everywhere else.");
  });

  it("leaves the password rules to the server and shows its reason", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json(
          { detail: { code: "password_rejected", message: "Use at least 12 characters." } },
          { status: 422 },
        ),
      ),
    );
    const { view } = render("reset", { passwordSet: true, canReset: true });

    type(view, "#guest-new-password", "short");
    type(view, "#guest-repeat-password", "short");
    await click(view, "Continue");

    expect(view.querySelector('[role="alert"]')?.textContent).toBe("Use at least 12 characters.");
  });

  it("shows the server's reason when a code or the current password is refused", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json(
          {
            detail: {
              code: "current_password_wrong",
              message: "The current password is not right.",
            },
          },
          { status: 403 },
        ),
      ),
    );
    const { view } = render("manage", { passwordSet: true, canReset: false });

    type(view, "#guest-current-password", "wrong wrong wrong");
    type(view, "#guest-new-password", "another long passphrase");
    type(view, "#guest-repeat-password", "another long passphrase");
    await click(view, "Continue");

    expect(view.querySelector('[role="alert"]')?.textContent).toBe(
      "The current password is not right.",
    );
  });

  it("goes straight to a new password after a forgotten-password link, without the old one", () => {
    const { view } = render("reset", { passwordSet: true, canReset: true });

    expect(view.querySelector("h2")?.textContent).toBe("Choose a new password");
    expect(view.querySelector("#guest-current-password")).toBeNull();
    expect(view.querySelector("#guest-new-password")).not.toBeNull();
  });
});
