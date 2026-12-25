// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MicrosoftMarketplacePage } from "./MicrosoftMarketplacePage";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;
let container: HTMLDivElement | null = null;

afterEach(() => {
  act(() => root?.unmount());
  container?.remove();
  root = null;
  container = null;
  vi.unstubAllGlobals();
});

function render(path: string): HTMLDivElement {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  act(() => {
    root!.render(
      <MemoryRouter initialEntries={[path]}>
        <MicrosoftMarketplacePage />
      </MemoryRouter>,
    );
  });
  return container;
}

function signInButton(view: HTMLElement): HTMLButtonElement | undefined {
  return Array.from(view.querySelectorAll("button")).find((button) =>
    button.textContent?.includes("Microsoft"),
  );
}

describe("Microsoft Marketplace landing page", () => {
  it("sends the purchase token, encoded once, to start the sign-in", () => {
    const location = { href: "" };
    vi.stubGlobal("location", location);
    // Microsoft URL-encodes the token on the landing URL; the router decodes it.
    const view = render("/marketplace/microsoft?token=ab%2Bcd%2Fef%3D%3D");

    act(() => signInButton(view)!.click());

    expect(location.href).toBe("/api/marketplace/microsoft/start?token=ab%2Bcd%2Fef%3D%3D");
  });

  it("explains where to come from when the page has no token", () => {
    const view = render("/marketplace/microsoft");

    expect(signInButton(view)).toBeUndefined();
    expect(view.textContent).toContain("Open this page from your Microsoft Marketplace purchase");
  });

  it("shows fixed text for a refusal code", () => {
    const view = render("/marketplace/microsoft?error=not_purchaser");

    expect(view.querySelector("[role=alert]")?.textContent).toBe(
      "Sign in with the Microsoft account that bought or uses this subscription.",
    );
  });

  it("never shows words from the link itself", () => {
    const view = render("/marketplace/microsoft?error=Your%20account%20is%20locked");

    const alert = view.querySelector("[role=alert]")?.textContent ?? "";
    expect(alert).toBe("Setting up your organization did not complete. Try again.");
    expect(view.textContent).not.toContain("locked");
  });
});
