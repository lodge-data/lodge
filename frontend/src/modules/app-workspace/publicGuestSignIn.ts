/**
 * Signing a guest in to a hosted app with a Lodge-issued link.
 *
 * An app in `guest_link` mode has no identity provider of the owner's. The
 * invited guest either signs in with Google, when the app's tenant has a
 * Google client, or types the address they were invited at and Lodge emails a
 * single-use link to it (answering the same whether or not the address was
 * invited). Either way the browser comes back to the app page with a link
 * secret in the URL fragment. The page removes the fragment from the address
 * bar before anything else, exchanges the secret once for a session credential
 * valid for this app only, and sends that credential with the app's reads.
 *
 * Google sign-in is a full-page round trip through the API
 * (`/guest/google`), which keeps its state, nonce and PKCE verifier in this
 * host's session cookie. A sign-in that did not produce a link comes back with
 * `#lodge_guest_google=failed` or `=not_invited` instead.
 *
 * The session credential is Lodge's own, not the user's identity from another
 * service: it is random, is revoked by suspension, removal or sign-out, and
 * names one app. Each use extends it on the server, up to a fixed limit from
 * sign-in, so it is kept in localStorage until that limit: a guest who opens
 * the app regularly is not asked to sign in again. The sandboxed app frame is
 * a different origin and never sees it.
 */

import { BASE_URL } from "@/api/client";
import type { SignInEnvironment } from "./publicAppSignIn";

export const GUEST_LINK_PARAM = "lodge_guest_link";
export const GUEST_GOOGLE_PARAM = "lodge_guest_google";
const SIGN_IN_PARAMS = [GUEST_LINK_PARAM, GUEST_GOOGLE_PARAM];
const LINK_SECRET = /^lgl_[A-Za-z0-9_-]{20,100}$/;
const SESSION_SECRET = /^lgs_[A-Za-z0-9_-]{20,100}$/;
const STORAGE_PREFIX = "lodge.public-app-guest-session:";

export interface GuestSession {
  session: string;
  /** When the server ends the session however much it is used. */
  renewableUntil: number;
}

/** Why a Google sign-in came back without a link. */
export type GuestGoogleOutcome = "failed" | "not_invited";

/** A guest route of one hosted app. */
export function guestEndpoint(link: string, path: string): string {
  return `${BASE_URL}/public-apps/${encodeURIComponent(link)}/guest/${path}`;
}

/** The sign-in link secret in the address fragment, if one is there and well formed. */
export function readGuestLink(
  env: Pick<SignInEnvironment, "location">,
): string | null {
  const params = new URLSearchParams(env.location.hash.replace(/^#/, ""));
  const secret = params.get(GUEST_LINK_PARAM);
  return secret !== null && LINK_SECRET.test(secret) ? secret : null;
}

/** What a Google sign-in that produced no link came back with, if anything. */
export function readGuestGoogleOutcome(
  env: Pick<SignInEnvironment, "location">,
): GuestGoogleOutcome | null {
  const params = new URLSearchParams(env.location.hash.replace(/^#/, ""));
  const outcome = params.get(GUEST_GOOGLE_PARAM);
  return outcome === "failed" || outcome === "not_invited" ? outcome : null;
}

/** Remove the secret or outcome from the address bar so it is never left in history. */
export function settleGuestLink(
  env: Pick<SignInEnvironment, "location" | "history">,
): void {
  const params = new URLSearchParams(env.location.hash.replace(/^#/, ""));
  if (!SIGN_IN_PARAMS.some((param) => params.has(param))) return;
  env.history.replaceState(
    env.history.state,
    "",
    env.location.pathname + env.location.search,
  );
}

const HOSTED_LINK = /^[A-Za-z0-9_-]{8,128}$/;

/** Whether a value has the shape of a hosted app's link. */
export function isHostedLink(value: string | null | undefined): value is string {
  return typeof value === "string" && HOSTED_LINK.test(value);
}

/**
 * Every guest session this browser keeps, as `{link, session}`, one per app;
 * ended ones are cleared on the way.
 */
export function keptGuestSessions(
  env: { keep: Pick<Storage, "getItem" | "setItem" | "removeItem" | "key" | "length">; now: () => number },
): { link: string; session: string }[] {
  const links: string[] = [];
  try {
    for (let index = 0; index < env.keep.length; index += 1) {
      const key = env.keep.key(index);
      if (key?.startsWith(STORAGE_PREFIX)) links.push(key.slice(STORAGE_PREFIX.length));
    }
  } catch {
    return [];
  }
  return links.flatMap((link) => {
    if (!isHostedLink(link)) return [];
    const session = loadGuestSession(link, env);
    return session ? [{ link, session }] : [];
  });
}

export function loadGuestSession(
  link: string,
  env: Pick<SignInEnvironment, "keep" | "now">,
): string | null {
  try {
    const raw = env.keep.getItem(STORAGE_PREFIX + link);
    if (raw === null) return null;
    const stored = JSON.parse(raw) as Partial<GuestSession>;
    if (
      typeof stored.session === "string" &&
      SESSION_SECRET.test(stored.session) &&
      typeof stored.renewableUntil === "number" &&
      stored.renewableUntil > env.now()
    ) {
      return stored.session;
    }
  } catch {
    // Unreadable or blocked storage is the same as no session.
  }
  clearGuestSession(link, env);
  return null;
}

export function saveGuestSession(
  link: string,
  value: GuestSession,
  env: Pick<SignInEnvironment, "keep">,
): void {
  try {
    env.keep.setItem(STORAGE_PREFIX + link, JSON.stringify(value));
  } catch {
    // Storage blocked: the session lives for this page load only.
  }
}

export function clearGuestSession(
  link: string,
  env: Pick<SignInEnvironment, "keep">,
): void {
  try {
    env.keep.removeItem(STORAGE_PREFIX + link);
  } catch {
    // Nothing to clear.
  }
}

/** Leave for Google; the API brings the browser back to this app. */
export function startGuestGoogleSignIn(
  link: string,
  env: Pick<SignInEnvironment, "navigate">,
): void {
  env.navigate(guestEndpoint(link, "google"));
}

export type LinkRequestResult = "accepted" | "failed";

/** Ask Lodge to email a sign-in link. "accepted" says nothing about whether the address is invited. */
export async function requestGuestLink(
  link: string,
  email: string,
  fetchImpl: typeof fetch = (input, init) => fetch(input, init),
): Promise<LinkRequestResult> {
  return requestGuestLinkAt(guestEndpoint(link, "sign-in-link"), email, fetchImpl);
}

/** Ask for a sign-in link at any route that answers like an app's: an organization's Apps page too. */
export async function requestGuestLinkAt(
  url: string,
  email: string,
  fetchImpl: typeof fetch = (input, init) => fetch(input, init),
): Promise<LinkRequestResult> {
  try {
    const response = await fetchImpl(url, {
      method: "POST",
      credentials: "omit",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({ email }),
    });
    return response.status === 202 ? "accepted" : "failed";
  } catch {
    return "failed";
  }
}

const pendingRedemptions = new Map<string, Promise<GuestSession | null>>();

/** A remounted page must share its one-use exchange until it has settled. */
export function redeemGuestLink(
  link: string,
  secret: string,
  fetchImpl: typeof fetch = (input, init) => fetch(input, init),
): Promise<GuestSession | null> {
  const key = `${link}:${secret}`;
  const pending = pendingRedemptions.get(key);
  if (pending) return pending;
  const exchange = exchangeGuestLink(link, secret, fetchImpl).finally(() => {
    pendingRedemptions.delete(key);
  });
  pendingRedemptions.set(key, exchange);
  return exchange;
}

/** Exchange a link secret for a session. `null` when the link is used, expired or unknown. */
async function exchangeGuestLink(
  link: string,
  secret: string,
  fetchImpl: typeof fetch = (input, init) => fetch(input, init),
): Promise<GuestSession | null> {
  try {
    const response = await fetchImpl(guestEndpoint(link, "session"), {
      method: "POST",
      credentials: "omit",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({ link: secret }),
    });
    if (!response.ok) return null;
    return parseGuestSession(await response.json());
  } catch {
    return null;
  }
}

/** A session the server issued, by link or password; `null` if malformed. */
export function parseGuestSession(body: unknown): GuestSession | null {
  if (typeof body !== "object" || body === null) return null;
  const { session, renewable_until: until } = body as Record<string, unknown>;
  // Use keeps the session alive on the server until this limit.
  const renewableUntil = typeof until === "string" ? Date.parse(until) : NaN;
  return isGuestSessionCredential(typeof session === "string" ? session : null) &&
    Number.isFinite(renewableUntil)
    ? { session: session as string, renewableUntil }
    : null;
}

/** Whether a credential is a guest's own Lodge-issued session, not a member's. */
export function isGuestSessionCredential(value: string | null): value is string {
  return value !== null && SESSION_SECRET.test(value);
}

/** Revoke the session on the server. Best effort: the credential is dropped locally either way. */
export async function endGuestSession(
  link: string,
  session: string,
  fetchImpl: typeof fetch = (input, init) => fetch(input, init),
): Promise<void> {
  try {
    await fetchImpl(guestEndpoint(link, "sign-out"), {
      method: "POST",
      credentials: "omit",
      headers: { Authorization: `Bearer ${session}` },
    });
  } catch {
    // The session still expires on its own.
  }
}
