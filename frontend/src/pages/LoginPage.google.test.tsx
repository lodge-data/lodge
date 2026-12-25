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

const BOTH = {
  oidc_enabled: false,
  provider_name: null,
  microsoft_enabled: true,
  google_enabled: true,
};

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

function googleButton(view: HTMLElement): HTMLButtonElement | undefined {
  return Array.from(view.querySelectorAll("button")).find((button) =>
    button.textContent?.includes("Continue with Google"),
  );
}

describe("Continue with Google on the login page", () => {
  it("shows the button beside Microsoft and password sign-in when Lodge offers it", async () => {
    const view = await renderLogin(BOTH);
    const buttons = Array.from(view.querySelectorAll("button")).map(
      (button) => button.textContent,
    );
    expect(googleButton(view)).toBeDefined();
    expect(buttons.some((label) => label?.includes("Microsoft"))).toBe(true);
    expect(view.querySelector('input[type="email"]')).not.toBeNull();
    expect(view.textContent).toContain("or");
  });

  it("shows Google's four-color mark inside the button", async () => {
    const view = await renderLogin(BOTH);
    const logo = googleButton(view)?.querySelector("svg");
    expect(logo?.getAttribute("aria-hidden")).toBe("true");
    const fills = Array.from(logo?.querySelectorAll("path") ?? []).map((path) =>
      path.getAttribute("fill"),
    );
    expect(fills).toEqual(["#EA4335", "#4285F4", "#FBBC05", "#34A853"]);
  });

  it("hides the button when Lodge does not offer it", async () => {
    expect(
      googleButton(await renderLogin({ ...BOTH, google_enabled: false })),
    ).toBeUndefined();
    expect(
      googleButton(
        await renderLogin({
          oidc_enabled: false,
          provider_name: null,
          microsoft_enabled: false,
        }),
      ),
    ).toBeUndefined();
  });

  it("sends the person to Google with the page they asked for", async () => {
    const location = { href: "" };
    const view = await renderLogin(BOTH, "/login?next=%2Fprojects%2Fp1");
    Object.defineProperty(window, "location", {
      value: location,
      configurable: true,
    });
    act(() => googleButton(view)!.click());
    expect(location.href).toBe(
      "/api/auth/google/authorize?next=%2Fprojects%2Fp1",
    );
  });

  it("shows why a Google sign-in was refused", async () => {
    const view = await renderLogin(
      BOTH,
      "/login?signin_error=google_two_step_enabled",
    );
    expect(view.textContent).toContain(
      "This account uses two-step verification.",
    );
  });

  it("names Google when Google finds no account and none can be created", async () => {
    const view = await renderLogin(
      BOTH,
      "/login?signin_error=google_no_account",
    );
    expect(view.textContent).toContain(
      "There is no Lodge account for this Google account, and new accounts cannot be created here.",
    );
  });

  it("gives an unknown Google refusal the Google fallback line, never the link's words", async () => {
    const view = await renderLogin(
      BOTH,
      "/login?signin_error=google_Call%20555-0100",
    );
    expect(view.textContent).not.toContain("555-0100");
    expect(view.textContent).toContain(
      "Continue with Google did not complete. Try again.",
    );
  });
});

describe("refusals while creating a free workspace on sign-in", () => {
  it.each([
    [
      "google_signup_unavailable",
      "Lodge could not create your workspace right now.",
    ],
    [
      "microsoft_signup_unavailable",
      "Lodge could not create your workspace right now.",
    ],
    [
      "google_signup_refused",
      "Lodge could not create a workspace for this account.",
    ],
    ["google_unreachable", "Google could not be reached."],
  ])("explains %s", async (code, text) => {
    const view = await renderLogin(BOTH, `/login?signin_error=${code}`);
    expect(view.textContent).toContain(text);
  });
});
