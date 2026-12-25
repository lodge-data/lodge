/**
 * How the hosted page of an app whose users sign in with the owner's accounts
 * gets their token: a redirect to the owner's sign-in page, or a handoff from
 * the owner's page that frames it.
 *
 * Redirect. The page sends the user to the app's sign-in URL with `return_to`
 * (this page) and a random `state` kept in sessionStorage. The owner's site
 * signs the user in and sends them back to `return_to` with
 * `#lodge_token=<JWT>&state=<state>`. The fragment never reaches a server or a
 * Referer; the page strips it from the address bar before doing anything else,
 * accepts the token only when `state` is the one it issued (and only once),
 * and keeps the token in memory.
 *
 * Embed. Framed by one of the app's embed origins, the page asks its parent
 * for a token with a request id, posted only to those exact origins, and takes
 * an answer only from the parent window itself, from one of those origins,
 * carrying that request id. It asks again whenever the token stops working.
 *
 * The token stays in this page's memory: the sandboxed app frame never sees it,
 * and a reload asks the owner's site again (which signs a user with a live
 * session straight back in) rather than leaving it in storage any script on
 * this origin could read.
 */

import type { PublishedAppTheme } from "./appTheme";
import type { PublicAppBadge } from "./publicAppBadge";

export const TOKEN_FRAGMENT_PARAM = "lodge_token";
export const STATE_PARAM = "state";
export const RETURN_TO_PARAM = "return_to";
export const TOKEN_REQUEST = "lodge-public-app-token-request";
export const TOKEN_RESPONSE = "lodge-public-app-token";
/** How long a token request waits for the parent before the user is signed out. */
export const EMBED_TOKEN_TIMEOUT_MS = 10_000;
/** A redirect to refresh an expired token runs at most once in this window. */
export const REFRESH_REDIRECT_INTERVAL_MS = 60_000;
const MAX_TOKEN_CHARS = 8192;
const COMPACT_JWS = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;
const PENDING_PREFIX = "lodge.public-app-sign-in:";
const REFRESHED_PREFIX = "lodge.public-app-refreshed:";

export interface PublicAppAccess {
  mode: "link" | "signed_in" | "guest_link" | "organization";
  sign_in_url: string | null;
  embed_origins: string[];
  /** The app's title, which the sign-in page names. For `guest_link` and `organization`. */
  app_name?: string;
  /** Whether a `guest_link` app's guests may sign in with Google. */
  google_sign_in?: boolean;
  /** The publisher's theme, so the sign-in page keeps the app's look. For `guest_link` and `organization`. */
  theme?: PublishedAppTheme;
  /** The publisher's logo, shown above the app's name: an inline image that loads nothing. */
  logo?: string;
  /** The "Built with Lodge" badge of a hosted app; `null` when its managers hid it. */
  badge?: PublicAppBadge | null;
}

/** The page's view of the browser, injectable for tests. */
export interface SignInEnvironment {
  location: Pick<Location, "origin" | "pathname" | "search" | "hash">;
  history: Pick<History, "replaceState" | "state">;
  /** This tab's storage: sign-in redirects in progress. */
  storage: Pick<Storage, "getItem" | "setItem" | "removeItem">;
  /** Storage that outlives the tab: a guest's Lodge session. */
  keep: Pick<Storage, "getItem" | "setItem" | "removeItem">;
  navigate: (url: string) => void;
  now: () => number;
  random: () => string;
}

export function browserSignInEnvironment(): SignInEnvironment {
  return {
    location: window.location,
    history: window.history,
    storage: window.sessionStorage,
    keep: window.localStorage,
    navigate: (url) => window.location.assign(url),
    now: () => Date.now(),
    random: () => {
      const bytes = crypto.getRandomValues(new Uint8Array(32));
      return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    },
  };
}

export function isEndUserToken(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length <= MAX_TOKEN_CHARS &&
    COMPACT_JWS.test(value)
  );
}

/** A stored value, or `null` when absent or storage is blocked. */
export function readStored(storage: SignInEnvironment["storage"], key: string): string | null {
  try {
    return storage.getItem(key);
  } catch {
    return null;
  }
}

/** Store a value, or remove it when `null`; blocked storage keeps nothing. */
export function writeStored(
  storage: SignInEnvironment["storage"],
  key: string,
  value: string | null,
) {
  try {
    if (value === null) storage.removeItem(key);
    else storage.setItem(key, value);
  } catch {
    // Storage blocked: the redirect then cannot be verified on return, and the
    // page shows the failed state rather than trusting an unverified token.
  }
}

/** The sign-in URL with this page as `return_to` and a fresh `state`. */
export function startSignInRedirect(
  link: string,
  signInUrl: string,
  env: SignInEnvironment,
): void {
  const state = env.random();
  writeStored(env.storage, PENDING_PREFIX + link, state);
  const target = new URL(signInUrl);
  target.searchParams.set(RETURN_TO_PARAM, env.location.origin + env.location.pathname);
  target.searchParams.set(STATE_PARAM, state);
  env.navigate(target.toString());
}

/** Whether a redirect left from this page and came back without a token. */
export function hasPendingSignIn(link: string, env: SignInEnvironment): boolean {
  return readStored(env.storage, PENDING_PREFIX + link) !== null;
}

export function clearPendingSignIn(link: string, env: SignInEnvironment): void {
  writeStored(env.storage, PENDING_PREFIX + link, null);
}

export type ReturnedToken =
  | { status: "none" }
  | { status: "token"; token: string }
  | { status: "rejected" };

function returnedParams(env: SignInEnvironment): { token: string | null; state: string | null } {
  const params = new URLSearchParams(env.location.hash.replace(/^#/, ""));
  return { token: params.get(TOKEN_FRAGMENT_PARAM), state: params.get(STATE_PARAM) };
}

/**
 * The token a sign-in redirect returned in the fragment, if any. Reads only:
 * the page settles the return once (`settleReturnedToken`). A token is accepted
 * only with the `state` this page stored.
 */
export function readReturnedToken(link: string, env: SignInEnvironment): ReturnedToken {
  const { token, state } = returnedParams(env);
  if (token === null && state === null) return { status: "none" };
  const expected = readStored(env.storage, PENDING_PREFIX + link);
  if (expected === null || state === null || state !== expected || !isEndUserToken(token)) {
    return { status: "rejected" };
  }
  return { status: "token", token };
}

/**
 * Remove a returned token from the address bar, whatever it holds, so it is
 * never left in history, bookmarks or a copied link, and spend the `state` it
 * came with. Does nothing when nothing was returned; safe to repeat.
 */
export function settleReturnedToken(link: string, env: SignInEnvironment): void {
  const { token, state } = returnedParams(env);
  if (token === null && state === null) return;
  env.history.replaceState(env.history.state, "", env.location.pathname + env.location.search);
  clearPendingSignIn(link, env);
}

/**
 * Whether an expired token may be refreshed by redirecting now. At most once a
 * minute, so a sign-in page that keeps returning unusable tokens cannot loop.
 */
export function claimRefreshRedirect(link: string, env: SignInEnvironment): boolean {
  const stored = readStored(env.storage, REFRESHED_PREFIX + link);
  const last = stored === null ? Number.NaN : Number(stored);
  if (Number.isFinite(last) && env.now() - last < REFRESH_REDIRECT_INTERVAL_MS) {
    return false;
  }
  writeStored(env.storage, REFRESHED_PREFIX + link, String(env.now()));
  return true;
}

export interface EmbedTokenSource {
  /** A fresh token from the parent page, or null when it has none or never answers. */
  request: (reason: "initial" | "refresh") => Promise<string | null>;
  dispose: () => void;
}

/**
 * Tokens from the page that frames this one, for the app's embed origins only.
 *
 * `event.origin` alone is not enough: any window can post to this one, so an
 * answer counts only when it comes from `parent` itself, from an allowed
 * origin (the one that answered first, once one has), and names the pending
 * request.
 */
export function createEmbedTokenSource({
  self,
  parent,
  allowedOrigins,
  random,
  timeoutMs = EMBED_TOKEN_TIMEOUT_MS,
}: {
  self: Pick<Window, "addEventListener" | "removeEventListener" | "setTimeout" | "clearTimeout">;
  parent: Pick<Window, "postMessage">;
  allowedOrigins: readonly string[];
  random: () => string;
  timeoutMs?: number;
}): EmbedTokenSource {
  let parentOrigin: string | null = null;
  const pending = new Map<string, (token: string | null) => void>();

  const onMessage = (event: MessageEvent<unknown>) => {
    if (event.source !== parent) return;
    if (!allowedOrigins.includes(event.origin)) return;
    if (parentOrigin !== null && event.origin !== parentOrigin) return;
    const data = event.data as { type?: unknown; requestId?: unknown; token?: unknown } | null;
    if (!data || data.type !== TOKEN_RESPONSE || typeof data.requestId !== "string") return;
    const settle = pending.get(data.requestId);
    if (!settle) return;
    if (data.token === null) {
      settle(null);
    } else if (isEndUserToken(data.token)) {
      parentOrigin = event.origin;
      settle(data.token);
    }
  };
  self.addEventListener("message", onMessage as EventListener);

  return {
    request(reason) {
      const requestId = random();
      return new Promise<string | null>((resolve) => {
        const timer = self.setTimeout(() => settle(null), timeoutMs);
        function settle(token: string | null) {
          if (!pending.has(requestId)) return;
          pending.delete(requestId);
          self.clearTimeout(timer);
          resolve(token);
        }
        pending.set(requestId, settle);
        const message = { type: TOKEN_REQUEST, requestId, reason };
        for (const origin of parentOrigin ? [parentOrigin] : allowedOrigins) {
          parent.postMessage(message, origin);
        }
      });
    },
    dispose() {
      self.removeEventListener("message", onMessage as EventListener);
      for (const settle of [...pending.values()]) settle(null);
    },
  };
}
