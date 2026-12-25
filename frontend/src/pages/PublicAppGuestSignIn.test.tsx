// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { PublicAppAccess } from "@/modules/app-workspace/publicAppSignIn";
import type { GuestGoogleOutcome } from "@/modules/app-workspace/publicGuestSignIn";
import { appGuestEndpoints } from "@/modules/app-workspace/guestSignInEndpoints";
import { GuestSignIn } from "./PublicAppGuestSignIn";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const LINK = `pub_${"c".repeat(40)}`;
const PNG_LOGO = `data:image/png;base64,${btoa("\x89PNG\r\n\x1a\n")}`;
const NOW = Date.parse("2026-11-16T12:00:00Z");
const GUEST_SESSION = {
  session: `lgs_${"s".repeat(43)}`,
  expires_at: "2026-12-16T12:00:00Z",
  renewable_until: "2027-02-14T12:00:00Z",
};
const access = (google: boolean, logo?: string): PublicAppAccess => ({
  mode: "guest_link",
  sign_in_url: null,
  embed_origins: [],
  app_name: "Acme Internal Ops",
  google_sign_in: google,
  ...(logo ? { logo } : {}),
});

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

type Answer = () => Response;

/**
 * Stands in for the server: each request is answered by the first route whose
 * path the URL ends with; a route given a list answers in turn. Lodge's
 * sign-in configuration says "no identity provider" unless a test says so.
 */
function serve(routes: Record<string, Answer | Answer[]>) {
  const all: Record<string, Answer | Answer[]> = {
    "/auth/oidc/config": () => Response.json({ oidc_enabled: false, provider_name: null }),
    ...routes,
  };
  const fetchImpl = vi.fn<typeof fetch>(async (input) => {
    const url = String(input);
    const path = Object.keys(all).find((suffix) => url.endsWith(suffix));
    if (!path) throw new Error(`unexpected request ${url}`);
    const route = all[path]!;
    const answer = Array.isArray(route) ? route.shift() : route;
    if (!answer) throw new Error(`no more answers for ${path}`);
    return answer();
  });
  vi.stubGlobal("fetch", fetchImpl);
  return fetchImpl;
}

async function renderSignIn({
  google = true,
  googleOutcome = null,
  reason = "required",
  logo,
}: {
  google?: boolean;
  googleOutcome?: GuestGoogleOutcome | null;
  reason?: "required" | "expired" | "rejected";
  logo?: string;
} = {}) {
  const navigate = vi.fn();
  const onPasswordSignedIn = vi.fn();
  const onMemberSignedIn = vi.fn(async () => "opened" as const);
  const keep = memoryStorage();
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () =>
    root!.render(
      <GuestSignIn
        endpoints={appGuestEndpoints(LINK, { navigate, keep, now: () => NOW })}
        access={access(google, logo)}
        reason={reason}
        googleOutcome={googleOutcome}
        env={{ navigate, keep, now: () => NOW }}
        onMemberSignedIn={onMemberSignedIn}
        onPasswordSignedIn={onPasswordSignedIn}
      />,
    ),
  );
  return { navigate, onPasswordSignedIn, onMemberSignedIn, keep, view: container };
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

function button(view: HTMLElement, label: string): HTMLButtonElement {
  const found = [...view.querySelectorAll("button")].find((b) => b.textContent === label);
  if (!found) throw new Error(`no button "${label}"`);
  return found;
}

async function click(view: HTMLElement, label: string) {
  await act(async () => {
    button(view, label).click();
  });
}

async function enterEmail(view: HTMLElement, email = "ada@example.com") {
  type(view, "#sign-in-email", email);
  await click(view, "Continue");
}

async function enterPassword(view: HTMLElement, password = "correct horse battery") {
  type(view, "#sign-in-password", password);
  await click(view, "Sign in");
}

const accepted: Answer = () => Response.json({ status: "accepted" }, { status: 202 });
const guestRefused: Answer = () =>
  Response.json({ detail: { code: "password_sign_in_failed", message: "x" } }, { status: 401 });
const guestCodeRequired: Answer = () =>
  Response.json({ detail: { code: "code_required", message: "x" } }, { status: 401 });

function alertText(view: HTMLElement) {
  return view.querySelector('[role="alert"]')?.textContent;
}

describe("the one sign-in card for guests and members", () => {
  it("lays out logo, name, line, Google, a divider, then one email field and Continue", async () => {
    serve({});
    const { view } = await renderSignIn({ logo: PNG_LOGO });

    const logo = view.querySelector<HTMLImageElement>('[data-testid="app-logo"]');
    expect(logo?.getAttribute("src")).toBe(PNG_LOGO);
    const order = [
      logo,
      view.querySelector("h1"),
      view.querySelector('[role="status"]'),
      button(view, "Sign in with Google"),
      view.querySelector('[role="separator"]'),
      view.querySelector("#sign-in-email"),
      button(view, "Continue"),
    ];
    for (const [index, node] of order.entries()) {
      expect(node, `item ${index}`).not.toBeNull();
      if (index > 0) {
        expect(
          order[index - 1]!.compareDocumentPosition(node!) & Node.DOCUMENT_POSITION_FOLLOWING,
        ).toBeTruthy();
      }
    }
    expect(view.querySelector('[role="separator"]')?.textContent).toBe("or");
    // One way in: no separate Lodge account button, no separate link form.
    expect(view.textContent).not.toContain("Lodge account");
    expect(view.textContent).not.toContain("Email me a sign-in link");
    expect(view.querySelectorAll("input")).toHaveLength(1);
  });

  it("sends the guest to Lodge's Google start for this app", async () => {
    serve({});
    const { navigate, view } = await renderSignIn();

    act(() => button(view, "Sign in with Google").click());

    expect(navigate).toHaveBeenCalledWith(`/api/public-apps/${LINK}/guest/google`);
    expect(button(view, "Opening Google").disabled).toBe(true);
  });

  it("shows only the email field when the app has no Google client", async () => {
    serve({});
    const { view } = await renderSignIn({ google: false });

    expect(view.textContent).not.toContain("Sign in with Google");
    expect(view.querySelector('[role="separator"]')).toBeNull();
    expect(view.querySelector("#sign-in-email")).not.toBeNull();
  });

  it("sends members to the deployment's identity provider when members sign in through one", async () => {
    serve({
      "/auth/oidc/config": () => Response.json({ oidc_enabled: true, provider_name: "Okta" }),
    });
    const { navigate, view } = await renderSignIn();

    act(() => button(view, "Sign in with Okta").click());

    expect(navigate).toHaveBeenCalledWith(
      `/api/auth/oidc/authorize?next=${encodeURIComponent(`/a/${LINK}`)}`,
    );
  });

  it.each([
    ["not_invited", "That Google account is not invited to this app. Use the address you were invited at."],
    ["failed", "Google sign-in did not finish. Try again."],
  ] as const)("says why a Google sign-in came back %s", async (outcome, message) => {
    serve({});
    const { view } = await renderSignIn({ googleOutcome: outcome });

    expect(alertText(view)).toBe(message);
    expect(button(view, "Sign in with Google")).toBeTruthy();
  });

  it("asks an expired visitor to sign in again", async () => {
    serve({});
    const { view } = await renderSignIn({ reason: "expired" });

    expect(view.querySelector('[role="status"]')?.textContent).toBe(
      "Your session ended. Sign in again.",
    );
  });

  it("always goes on to the password after Continue, saying a guest without one gets a link", async () => {
    const fetchImpl = serve({ "/guest/continue": accepted });
    const { view } = await renderSignIn();

    await enterEmail(view, " nobody@example.com ");

    expect(fetchImpl).toHaveBeenCalledWith(
      `/api/public-apps/${LINK}/guest/continue`,
      expect.objectContaining({
        method: "POST",
        credentials: "omit",
        body: JSON.stringify({ email: "nobody@example.com" }),
      }),
    );
    expect(view.querySelector("#sign-in-password")).not.toBeNull();
    expect(view.textContent).toContain(
      "No password yet? If you were invited, a sign-in link is on its way to this address.",
    );
    expect(view.querySelector<HTMLInputElement>('input[autocomplete="username"]')?.value).toBe(
      "nobody@example.com",
    );
  });

  it("signs a guest in with the password, then a code, keeping only the guest session", async () => {
    const fetchImpl = serve({
      "/guest/continue": accepted,
      "/guest/password-session": [guestCodeRequired, () => Response.json(GUEST_SESSION)],
    });
    const { view, keep, onPasswordSignedIn, onMemberSignedIn } = await renderSignIn();

    await enterEmail(view);
    await enterPassword(view);
    expect(view.textContent).toContain(
      "Lost your authenticator? Enter one of your recovery codes instead.",
    );
    type(view, "#sign-in-code", "123456");
    await click(view, "Continue");

    const bodies = fetchImpl.mock.calls
      .filter(([url]) => String(url).endsWith("/guest/password-session"))
      .map(([, init]) => JSON.parse(String((init as RequestInit).body)));
    expect(bodies).toEqual([
      { email: "ada@example.com", password: "correct horse battery", code: "" },
      { email: "ada@example.com", password: "correct horse battery", code: "123456" },
    ]);
    expect(onPasswordSignedIn).toHaveBeenCalledOnce();
    expect(onMemberSignedIn).not.toHaveBeenCalled();
    expect(JSON.parse(keep.items.get(`lodge.public-app-guest-session:${LINK}`)!).session).toBe(
      GUEST_SESSION.session,
    );
    const kept = [...keep.items.values()].join(" ");
    expect(kept).not.toContain("ada@example.com");
    expect(kept).not.toContain("correct horse battery");
  });

  it("signs a member in through Lodge's own sign-in, with their code, on the same card", async () => {
    const fetchImpl = serve({
      "/guest/continue": accepted,
      "/guest/password-session": guestRefused,
      "/auth/login": () => Response.json({ mfa_required: true, challenge_token: "chal" }),
      "/auth/mfa/verify": () => Response.json({ ok: true }),
    });
    const { view, onMemberSignedIn, onPasswordSignedIn } = await renderSignIn();

    await enterEmail(view, "member@acme.example");
    await enterPassword(view);
    expect(view.textContent).not.toContain("recovery codes");
    type(view, "#sign-in-code", "654321");
    await click(view, "Continue");

    expect(fetchImpl).toHaveBeenCalledWith(
      "/api/auth/login",
      expect.objectContaining({
        body: JSON.stringify({
          email: "member@acme.example",
          password: "correct horse battery",
        }),
      }),
    );
    expect(fetchImpl).toHaveBeenCalledWith(
      "/api/auth/mfa/verify",
      expect.objectContaining({
        body: JSON.stringify({ challenge_token: "chal", code: "654321" }),
      }),
    );
    expect(onMemberSignedIn).toHaveBeenCalledOnce();
    expect(onPasswordSignedIn).not.toHaveBeenCalled();
  });

  it("opens the app for a member whose account asks for no code", async () => {
    serve({
      "/guest/continue": accepted,
      "/guest/password-session": guestRefused,
      "/auth/login": () => Response.json({ access_token: "set as a cookie" }),
    });
    const { view, onMemberSignedIn } = await renderSignIn();

    await enterEmail(view);
    await enterPassword(view);

    expect(onMemberSignedIn).toHaveBeenCalledOnce();
  });

  it("refuses alike whoever the address is, never in Lodge's own words, and clears the password", async () => {
    serve({
      "/guest/continue": accepted,
      "/guest/password-session": guestRefused,
      "/auth/login": () => Response.json({ detail: "Account locked" }, { status: 401 }),
    });
    const { view, onMemberSignedIn, onPasswordSignedIn } = await renderSignIn();

    await enterEmail(view);
    await enterPassword(view, "wrong password here");

    expect(alertText(view)).toBe("That email and password do not match.");
    expect(view.querySelector<HTMLInputElement>("#sign-in-password")?.value).toBe("");
    expect(onMemberSignedIn).not.toHaveBeenCalled();
    expect(onPasswordSignedIn).not.toHaveBeenCalled();
  });

  it("asks whoever tried too often to wait", async () => {
    serve({
      "/guest/continue": () =>
        new Response(null, { status: 429, headers: { "Retry-After": "120" } }),
    });
    const { view } = await renderSignIn();

    await enterEmail(view);

    expect(alertText(view)).toBe("Too many tries. Wait a few minutes and try again.");
    expect(view.querySelector("#sign-in-password")).toBeNull();
  });

  it("sends the usual sign-in link for a forgotten password and remembers to offer a reset", async () => {
    const fetchImpl = serve({
      "/guest/continue": accepted,
      "/guest/sign-in-link": () => new Response(null, { status: 202 }),
    });
    const { view, keep } = await renderSignIn();

    await enterEmail(view);
    await click(view, "Forgot password?");

    expect(fetchImpl).toHaveBeenCalledWith(
      `/api/public-apps/${LINK}/guest/sign-in-link`,
      expect.objectContaining({ body: JSON.stringify({ email: "ada@example.com" }) }),
    );
    expect(keep.items.get(`lodge.public-app-guest-reset:${LINK}`)).toBe(String(NOW));
    expect(view.textContent).toContain("Open it on this device to choose a new password.");
    await click(view, "Back to sign in");
    expect(view.querySelector("#sign-in-email")).not.toBeNull();
  });

  it("draws Google's own G mark from Lodge, never from Google", async () => {
    serve({});
    const { view } = await renderSignIn();

    const mark = button(view, "Sign in with Google").querySelector("img");
    expect(mark?.getAttribute("src")).toBe("/connector-logos/google-workspace.svg");
    expect(button(view, "Sign in with Google").className).toContain("dark:bg-[#131314]");
  });

  it("shows no logo when the publisher set none", async () => {
    serve({});
    const { view } = await renderSignIn();

    expect(view.querySelector('[data-testid="app-logo"]')).toBeNull();
    expect(view.querySelector("h1")?.textContent).toBe("Acme Internal Ops");
  });

  it("draws a single-color SVG logo in the page's text color so it reads in dark mode too", async () => {
    serve({});
    const svg = `data:image/svg+xml;base64,${btoa('<svg xmlns="http://www.w3.org/2000/svg"><path fill="currentColor" d="M0 0h1v1z"/></svg>')}`;
    const { view } = await renderSignIn({ logo: svg });

    const logo = view.querySelector<HTMLElement>('[data-testid="app-logo"]');
    expect(logo?.tagName).toBe("SPAN");
    expect(logo?.className).toContain("bg-foreground");
  });
});
