// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

import { MemberSignIn, type MemberOpened } from "./PublicAppMemberSignIn";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const LINK = `pub_${"c".repeat(40)}`;
const PASSWORD_ONLY = { oidc_enabled: false, provider_name: null };

let root: Root | null = null;
let container: HTMLDivElement | null = null;

afterEach(() => {
  act(() => root?.unmount());
  container?.remove();
  root = null;
  container = null;
  vi.unstubAllGlobals();
});

/** Answers each request path in turn with the next response queued for it. */
function stubLodge(answers: Record<string, Response[]>) {
  const fetchImpl = vi.fn(async (url: string) => {
    const path = Object.keys(answers).find((key) => url.startsWith(key));
    const next = path ? answers[path].shift() : undefined;
    if (!next) throw new Error(`unexpected request ${url}`);
    return next;
  });
  vi.stubGlobal("fetch", fetchImpl);
  return fetchImpl;
}

async function renderMember(opened: MemberOpened = "opened") {
  const onSignedIn = vi.fn(async () => opened);
  const navigate = vi.fn();
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root!.render(<MemberSignIn link={LINK} onSignedIn={onSignedIn} navigate={navigate} />);
  });
  return { onSignedIn, navigate, view: container };
}

function type(view: HTMLElement, selector: string, value: string) {
  const input = view.querySelector(selector) as HTMLInputElement;
  const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
  act(() => {
    setValue.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

async function submit(view: HTMLElement) {
  await act(async () => {
    view.querySelector("form")!.requestSubmit();
  });
}

function body(fetchImpl: ReturnType<typeof stubLodge>, index: number): unknown {
  const init = fetchImpl.mock.calls[index] as unknown as [string, RequestInit];
  return JSON.parse(String(init[1].body));
}

describe("a member signing in on the app's own page", () => {
  it("signs in with Lodge on this host, then opens the app as the member", async () => {
    const fetchImpl = stubLodge({
      "/api/auth/oidc/config": [Response.json(PASSWORD_ONLY)],
      "/api/auth/login": [Response.json({ id: "u1", email: "mark@acme.example" })],
    });
    const { view, onSignedIn, navigate } = await renderMember();

    type(view, "#member-email", "mark@acme.example");
    type(view, "#member-password", "hunter2-correct");
    await submit(view);

    expect(fetchImpl.mock.calls[1][0]).toBe("/api/auth/login");
    expect(body(fetchImpl, 1)).toEqual({ email: "mark@acme.example", password: "hunter2-correct" });
    expect(onSignedIn).toHaveBeenCalledOnce();
    expect(navigate).not.toHaveBeenCalled();
  });

  it("asks for the authenticator code when the account requires one", async () => {
    const fetchImpl = stubLodge({
      "/api/auth/oidc/config": [Response.json(PASSWORD_ONLY)],
      "/api/auth/login": [Response.json({ mfa_required: true, challenge_token: "challenge-1" })],
      "/api/auth/mfa/verify": [Response.json({ id: "u1" })],
    });
    const { view, onSignedIn } = await renderMember();

    type(view, "#member-email", "mark@acme.example");
    type(view, "#member-password", "hunter2-correct");
    await submit(view);
    expect(onSignedIn).not.toHaveBeenCalled();

    type(view, "#member-code", "123456");
    await submit(view);

    expect(body(fetchImpl, 2)).toEqual({ challenge_token: "challenge-1", code: "123456" });
    expect(onSignedIn).toHaveBeenCalledOnce();
  });

  it("shows Lodge's refusal and stays on the page", async () => {
    stubLodge({
      "/api/auth/oidc/config": [Response.json(PASSWORD_ONLY)],
      "/api/auth/login": [Response.json({ detail: "Invalid email or password" }, { status: 401 })],
    });
    const { view, onSignedIn } = await renderMember();

    type(view, "#member-email", "mark@acme.example");
    type(view, "#member-password", "wrong");
    await submit(view);

    expect(view.querySelector('[role="alert"]')?.textContent).toBe("Invalid email or password");
    expect(onSignedIn).not.toHaveBeenCalled();
  });

  it("tells an account from another organization it cannot open this app", async () => {
    stubLodge({
      "/api/auth/oidc/config": [Response.json(PASSWORD_ONLY)],
      "/api/auth/login": [Response.json({ id: "u2" })],
    });
    const { view } = await renderMember("not_member");

    type(view, "#member-email", "someone@other.example");
    type(view, "#member-password", "their-password");
    await submit(view);

    expect(view.querySelector('[role="alert"]')?.textContent).toContain(
      "This Lodge account cannot open this app.",
    );
  });

  it("sends members to the deployment's identity provider and back to this app", async () => {
    stubLodge({
      "/api/auth/oidc/config": [Response.json({ oidc_enabled: true, provider_name: "Okta" })],
    });
    const { view, navigate } = await renderMember();

    const sso = [...view.querySelectorAll("button")].find((b) => b.textContent === "Sign in with Okta");
    act(() => sso!.click());

    expect(navigate).toHaveBeenCalledWith(
      `/api/auth/oidc/authorize?${new URLSearchParams({ next: `/a/${LINK}` })}`,
    );
    expect(view.querySelector("#member-password")).toBeNull();
  });
});
