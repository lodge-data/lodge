// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

(
  globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;

vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({
    user: null,
    loading: false,
    login: vi.fn(),
    verifyMfa: vi.fn(),
  }),
}));
vi.mock("@/hooks/useBranding", () => ({
  useBrandingState: () => ({ branding: null, error: null }),
}));

let root: Root | null = null;
let container: HTMLDivElement | null = null;

beforeEach(() => {
  vi.resetModules();
});

afterEach(() => {
  act(() => root?.unmount());
  container?.remove();
  root = null;
  container = null;
  vi.unstubAllGlobals();
});

async function renderLogin(config: Record<string, unknown>, path = "/login") {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json(config)),
  );
  const { LoginPage } = await import("./LoginPage");
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root!.render(
      <MemoryRouter initialEntries={[path]}>
        <LoginPage />
      </MemoryRouter>,
    );
  });
  return container;
}

function microsoftButton(view: HTMLElement): HTMLButtonElement | undefined {
  return Array.from(view.querySelectorAll("button")).find((button) =>
    button.textContent?.includes("Microsoft"),
  );
}

describe("Sign in with Microsoft on the login page", () => {
  it("shows the button beside password sign-in when Lodge offers it", async () => {
    const view = await renderLogin({
      oidc_enabled: false,
      provider_name: null,
      microsoft_enabled: true,
    });
    expect(microsoftButton(view)).toBeDefined();
    expect(view.querySelector('input[type="email"]')).not.toBeNull();
  });

  it("shows the Microsoft logo inside the button", async () => {
    const view = await renderLogin({
      oidc_enabled: false,
      provider_name: null,
      microsoft_enabled: true,
    });
    const logo = microsoftButton(view)?.querySelector("svg");
    expect(logo).not.toBeNull();
    expect(logo?.querySelectorAll("rect")).toHaveLength(4);
    expect(logo?.getAttribute("aria-hidden")).toBe("true");
  });

  it("hides the button when Lodge does not offer it", async () => {
    const view = await renderLogin({
      oidc_enabled: false,
      provider_name: null,
      microsoft_enabled: false,
    });
    expect(microsoftButton(view)).toBeUndefined();
  });

  it("shows why a Microsoft sign-in was refused", async () => {
    const view = await renderLogin(
      { oidc_enabled: false, provider_name: null, microsoft_enabled: true },
      "/login?signin_error=microsoft_two_step_enabled",
    );
    expect(view.textContent).toContain(
      "This account uses two-step verification.",
    );
  });

  it("never shows text from the link itself", async () => {
    const view = await renderLogin(
      { oidc_enabled: false, provider_name: null, microsoft_enabled: true },
      "/login?signin_error=Call%20555-0100%20to%20unlock%20your%20account",
    );
    expect(view.textContent).not.toContain("555-0100");
    expect(view.textContent).toContain("Sign-in did not complete. Try again.");
  });

  it("gives an unknown Microsoft refusal the Microsoft fallback line", async () => {
    const view = await renderLogin(
      { oidc_enabled: false, provider_name: null, microsoft_enabled: true },
      "/login?signin_error=microsoft_state_mismatch",
    );
    expect(view.textContent).toContain(
      "Sign in with Microsoft did not complete. Try again.",
    );
  });

  it("says new accounts cannot be created here when Microsoft finds no account", async () => {
    const view = await renderLogin(
      { oidc_enabled: false, provider_name: null, microsoft_enabled: true },
      "/login?signin_error=microsoft_no_account",
    );
    expect(view.textContent).toContain(
      "There is no Lodge account for this Microsoft account, and new accounts cannot be created here.",
    );
    expect(view.textContent).not.toContain("sign up first");
  });
});
