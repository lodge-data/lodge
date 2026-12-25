import { describe, expect, it, vi } from "vitest";
import {
  claimRefreshRedirect,
  createEmbedTokenSource,
  hasPendingSignIn,
  startSignInRedirect,
  readReturnedToken,
  settleReturnedToken,
  TOKEN_REQUEST,
  TOKEN_RESPONSE,
  type SignInEnvironment,
} from "./publicAppSignIn";

const LINK = `exapp_${"a".repeat(48)}`;
const JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1MSJ9.c2lnbmF0dXJl";
const ORIGIN = "https://fans.example.com";

function environment(hash = "") {
  const stored = new Map<string, string>();
  const navigate = vi.fn();
  const replaceState = vi.fn();
  let counter = 0;
  const env: SignInEnvironment = {
    location: {
      origin: "https://lodge.test",
      pathname: `/a/${LINK}`,
      search: "?view=1",
      hash,
    },
    history: { state: null, replaceState },
    storage: {
      getItem: (key) => stored.get(key) ?? null,
      setItem: (key, value) => void stored.set(key, value),
      removeItem: (key) => void stored.delete(key),
    },
    keep: { getItem: () => null, setItem: () => undefined, removeItem: () => undefined },
    navigate,
    now: () => 1_000_000,
    random: () => `state-${++counter}`,
  };
  return { env, navigate, replaceState, stored };
}

describe("sign-in redirect", () => {
  it("sends the user to sign in with this page as return_to and a fresh state", () => {
    const { env, navigate } = environment();

    startSignInRedirect(LINK, "https://fans.example.com/sign-in?next=x", env);

    const target = new URL(navigate.mock.calls[0][0] as string);
    expect(target.origin + target.pathname).toBe("https://fans.example.com/sign-in");
    expect(target.searchParams.get("next")).toBe("x");
    expect(target.searchParams.get("return_to")).toBe(`https://lodge.test/a/${LINK}`);
    expect(target.searchParams.get("state")).toBe("state-1");
    expect(hasPendingSignIn(LINK, env)).toBe(true);
  });

  it("accepts the returned token once, with the state it issued, and strips the fragment", () => {
    const { env, replaceState } = environment();
    startSignInRedirect(LINK, "https://fans.example.com/sign-in", env);
    env.location.hash = `#lodge_token=${JWT}&state=state-1`;

    const returned = readReturnedToken(LINK, env);
    settleReturnedToken(LINK, env);

    expect(returned).toEqual({ status: "token", token: JWT });
    expect(replaceState).toHaveBeenCalledWith(null, "", `/a/${LINK}?view=1`);
    expect(hasPendingSignIn(LINK, env)).toBe(false);
    // Spent: the same fragment cannot be replayed.
    expect(readReturnedToken(LINK, env)).toEqual({ status: "rejected" });
  });

  it("rejects a token returned with a state this page did not issue", () => {
    const { env, replaceState } = environment();
    startSignInRedirect(LINK, "https://fans.example.com/sign-in", env);
    env.location.hash = `#lodge_token=${JWT}&state=forged`;

    expect(readReturnedToken(LINK, env)).toEqual({ status: "rejected" });
    // The fragment is stripped even when the token is refused.
    settleReturnedToken(LINK, env);
    expect(replaceState).toHaveBeenCalledOnce();
  });

  it("rejects a token nobody asked for and anything that is not a JWT", () => {
    const unsolicited = environment(`#lodge_token=${JWT}&state=state-1`);
    expect(readReturnedToken(LINK, unsolicited.env)).toEqual({ status: "rejected" });

    const { env } = environment();
    startSignInRedirect(LINK, "https://fans.example.com/sign-in", env);
    env.location.hash = "#lodge_token=<script>&state=state-1";
    expect(readReturnedToken(LINK, env)).toEqual({ status: "rejected" });
  });

  it("leaves an address with no returned token alone", () => {
    const { env, replaceState } = environment("#section-2");

    expect(readReturnedToken(LINK, env)).toEqual({ status: "none" });
    settleReturnedToken(LINK, env);
    expect(replaceState).not.toHaveBeenCalled();
  });

  it("refreshes by redirect at most once a minute", () => {
    const { env } = environment();
    let now = 1_000_000;
    env.now = () => now;

    expect(claimRefreshRedirect(LINK, env)).toBe(true);
    now += 30_000;
    expect(claimRefreshRedirect(LINK, env)).toBe(false);
    now += 31_000;
    expect(claimRefreshRedirect(LINK, env)).toBe(true);
  });
});

function frames() {
  const listeners = new Set<(event: MessageEvent) => void>();
  const self = {
    addEventListener: (_: string, listener: EventListener) =>
      void listeners.add(listener as (event: MessageEvent) => void),
    removeEventListener: (_: string, listener: EventListener) =>
      void listeners.delete(listener as (event: MessageEvent) => void),
    setTimeout: ((fn: () => void, ms: number) => globalThis.setTimeout(fn, ms)) as unknown as Window["setTimeout"],
    clearTimeout: ((id: number) => globalThis.clearTimeout(id)) as Window["clearTimeout"],
  };
  const parent = { postMessage: vi.fn() };
  const deliver = (source: unknown, origin: string, data: unknown) => {
    for (const listener of [...listeners]) {
      listener({ source, origin, data } as MessageEvent);
    }
  };
  return { self, parent, deliver };
}

describe("embed token handoff", () => {
  function source(timeoutMs = 1000) {
    const env = frames();
    let n = 0;
    const tokens = createEmbedTokenSource({
      self: env.self,
      parent: env.parent,
      allowedOrigins: [ORIGIN, "https://other.example.com"],
      random: () => `req-${++n}`,
      timeoutMs,
    });
    return { ...env, tokens };
  }

  it("asks only the allowed origins and takes the answer to its own request", async () => {
    const { parent, deliver, tokens } = source();

    const pending = tokens.request("initial");
    expect(parent.postMessage).toHaveBeenCalledWith(
      { type: TOKEN_REQUEST, requestId: "req-1", reason: "initial" },
      ORIGIN,
    );
    expect(parent.postMessage).toHaveBeenCalledWith(
      expect.anything(),
      "https://other.example.com",
    );
    deliver(parent, ORIGIN, { type: TOKEN_RESPONSE, requestId: "req-1", token: JWT });

    await expect(pending).resolves.toBe(JWT);
  });

  it("ignores a token from a wrong origin, another window, or another request", async () => {
    const { parent, deliver, tokens } = source(50);

    const pending = tokens.request("initial");
    deliver(parent, "https://evil.example.com", { type: TOKEN_RESPONSE, requestId: "req-1", token: JWT });
    deliver({ postMessage() {} }, ORIGIN, { type: TOKEN_RESPONSE, requestId: "req-1", token: JWT });
    deliver(parent, ORIGIN, { type: TOKEN_RESPONSE, requestId: "req-9", token: JWT });
    deliver(parent, ORIGIN, { type: TOKEN_RESPONSE, requestId: "req-1", token: "not a jwt" });

    await expect(pending).resolves.toBeNull();
  });

  it("asks again on expiry, now only of the origin that answered first", async () => {
    const { parent, deliver, tokens } = source();
    const first = tokens.request("initial");
    deliver(parent, ORIGIN, { type: TOKEN_RESPONSE, requestId: "req-1", token: JWT });
    await first;
    parent.postMessage.mockClear();

    const refreshed = tokens.request("refresh");
    deliver(parent, "https://other.example.com", {
      type: TOKEN_RESPONSE,
      requestId: "req-2",
      token: JWT,
    });
    deliver(parent, ORIGIN, { type: TOKEN_RESPONSE, requestId: "req-2", token: null });

    expect(parent.postMessage).toHaveBeenCalledTimes(1);
    expect(parent.postMessage).toHaveBeenCalledWith(
      { type: TOKEN_REQUEST, requestId: "req-2", reason: "refresh" },
      ORIGIN,
    );
    await expect(refreshed).resolves.toBeNull();
  });
});
