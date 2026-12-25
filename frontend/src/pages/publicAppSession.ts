/**
 * Loading a hosted public app, and keeping its user signed in.
 *
 * An anyone-with-the-link app loads with no token. An app whose users sign in
 * answers 401 with where they sign in; the page then takes a token returned
 * from the owner's sign-in page, asks the owner's page that frames it, or sends
 * the user to sign in. See `publicAppSignIn.ts` for how each token is accepted.
 * An organization app exchanges the member's Lodge session on this host for a
 * credential (`publicOrganizationSignIn.ts`); a guest app does too, so members
 * of its organization open it as themselves, and otherwise asks the guest to
 * sign in. Members without a Lodge session sign in on the app's own page.
 *
 * Nothing here loops: the page redirects on its own only when it holds no
 * token and no redirect is already outstanding, or to replace a token that
 * worked and expired (at most once a minute). A token fresh from sign-in that
 * the server refuses ends in the failed state with a button, never another
 * automatic redirect.
 */

import { parseAppLogo } from "@/modules/app-workspace/appLogo";
import {
  parsePublicAppBadge,
  type PublicAppBadge,
} from "@/modules/app-workspace/publicAppBadge";
import { BASE_URL } from "@/api/client";
import { publicViewAsHeaders, type PublicViewAs } from "./publicAppViewAs";
import {
  parsePublishedAppTheme,
  type PublishedAppTheme,
} from "@/modules/app-workspace/appTheme";
import type { PublicAppRoute } from "@/modules/app-workspace/publicAppBridge";
import {
  clearGuestSession,
  loadGuestSession,
  redeemGuestLink,
  saveGuestSession,
} from "@/modules/app-workspace/publicGuestSignIn";
import {
  exchangeOrganizationSession,
  isMemberCredential,
} from "@/modules/app-workspace/publicOrganizationSignIn";
import {
  claimRefreshRedirect,
  clearPendingSignIn,
  hasPendingSignIn,
  startSignInRedirect,
  type EmbedTokenSource,
  type PublicAppAccess,
  type ReturnedToken,
  type SignInEnvironment,
} from "@/modules/app-workspace/publicAppSignIn";

export interface PublicAppManifest {
  name: string;
  revision: number;
  bundle: { url: string; sha256: string; integrity: string };
  css: string;
  theme: PublishedAppTheme;
  routes: PublicAppRoute[];
  operation_routes?: PublicAppRoute[];
  access: PublicAppAccess;
  /** The "Built with Lodge" badge; `null` when the app's managers hid it. */
  badge?: PublicAppBadge | null;
}

/** Why the user is not signed in. */
export type SignedOutReason = "required" | "expired" | "rejected";

export type LoadState =
  | { status: "loading" }
  | { status: "unavailable" }
  | { status: "failed" }
  /** A guest who signed in but may not read: suspended, or a minor awaiting consent. */
  | { status: "refused"; code: string; message: string }
  | { status: "signed_out"; reason: SignedOutReason; access: PublicAppAccess }
  | { status: "ready"; manifest: PublicAppManifest; javascript: string };

type Loaded =
  | Exclude<LoadState, { status: "signed_out" | "loading" }>
  | { status: "sign_in"; access: PublicAppAccess };

function authorization(bearer: string | null): Record<string, string> {
  return bearer ? { Authorization: `Bearer ${bearer}` } : {};
}

/** What a refused manifest or bundle means; `null` when it was served. */
async function refusal(response: Response): Promise<Loaded | null> {
  if (response.status === 404) return { status: "unavailable" };
  if (response.status === 403) {
    const body = (await response.json().catch(() => null)) as {
      detail?: { code?: unknown; message?: unknown };
    } | null;
    const { code, message } = body?.detail ?? {};
    if (typeof code === "string" && typeof message === "string") {
      return { status: "refused", code, message };
    }
    return { status: "failed" };
  }
  if (response.status === 401) {
    const body = (await response.json().catch(() => null)) as {
      detail?: {
        sign_in_url?: unknown;
        embed_origins?: unknown;
        mode?: unknown;
        app_name?: unknown;
        google_sign_in?: unknown;
        theme?: unknown;
        logo?: unknown;
        badge?: unknown;
      };
    } | null;
    const detail = body?.detail ?? {};
    const lodgeIssued = detail.mode === "guest_link" || detail.mode === "organization";
    const theme = lodgeIssued ? parsePublishedAppTheme(detail.theme) : null;
    const logo = lodgeIssued ? parseAppLogo(detail.logo) : undefined;
    return {
      status: "sign_in",
      access: {
        mode: lodgeIssued ? (detail.mode as "guest_link" | "organization") : "signed_in",
        sign_in_url: typeof detail.sign_in_url === "string" ? detail.sign_in_url : null,
        embed_origins: Array.isArray(detail.embed_origins)
          ? detail.embed_origins.filter((o): o is string => typeof o === "string")
          : [],
        ...(lodgeIssued && typeof detail.app_name === "string"
          ? { app_name: detail.app_name }
          : {}),
        ...(detail.mode === "guest_link"
          ? { google_sign_in: detail.google_sign_in === true }
          : {}),
        ...(theme ? { theme } : {}),
        ...(logo ? { logo } : {}),
        badge: parsePublicAppBadge(detail.badge),
      },
    };
  }
  return response.ok ? null : { status: "failed" };
}

export async function loadPublicApp(
  link: string,
  bearer: string | null,
  signal: AbortSignal,
  viewAs: PublicViewAs | null = null,
): Promise<Loaded> {
  const manifestResponse = await fetch(
    `${BASE_URL}/public-apps/${encodeURIComponent(link)}`,
    {
      credentials: "omit",
      signal,
      headers: {
        Accept: "application/json",
        ...authorization(bearer),
        ...publicViewAsHeaders(viewAs),
      },
    },
  );
  const refusedManifest = await refusal(manifestResponse);
  if (refusedManifest) return refusedManifest;
  const served = (await manifestResponse.json()) as PublicAppManifest;
  const manifest = { ...served, badge: parsePublicAppBadge(served.badge) };
  // The address names the content; the integrity check makes the browser
  // refuse any other bytes.
  const bundleResponse = await fetch(manifest.bundle.url, {
    credentials: "omit",
    integrity: manifest.bundle.integrity,
    signal,
    headers: { ...authorization(bearer), ...publicViewAsHeaders(viewAs) },
  });
  const refusedBundle = await refusal(bundleResponse);
  if (refusedBundle) return refusedBundle;
  return { status: "ready", manifest, javascript: await bundleResponse.text() };
}

export interface PublicAppSession {
  link: string;
  env: SignInEnvironment;
  /** What a sign-in redirect returned in the address, read once per page load. */
  returned: ReturnedToken;
  /** The guest sign-in link secret in the address (emailed or from Google), read once per page load. */
  guestLink: string | null;
  /** The framing page's token source, when the page is framed. */
  embed: (access: PublicAppAccess) => EmbedTokenSource | null;
  /** The user's token, kept in memory only. */
  token: { current: string | null };
  /** Populated only by the first-party Lodge-session exchange. */
  operationToken?: { current: string | null };
  signal: AbortSignal;
  load?: typeof loadPublicApp;
  /** An administrator viewing the app as one of its viewers, read only. */
  viewAs?: PublicViewAs | null;
}

async function withToken(
  session: PublicAppSession,
  bearer: string,
  access: PublicAppAccess,
): Promise<LoadState> {
  const loaded = await (session.load ?? loadPublicApp)(session.link, bearer, session.signal);
  if (loaded.status === "sign_in") return { status: "signed_out", reason: "rejected", access };
  if (loaded.status === "ready") session.token.current = bearer;
  return loaded;
}

/** Open the app with a token the framing page hands over. */
async function fromEmbed(
  session: PublicAppSession,
  embed: EmbedTokenSource,
  access: PublicAppAccess,
): Promise<LoadState> {
  const handed = await embed.request("initial");
  if (!handed) return { status: "signed_out", reason: "required", access };
  return withToken(session, handed, access);
}

/** A guest app opened with a session this browser holds, or with the link just used. */
async function openGuestApp(session: PublicAppSession): Promise<LoadState | null> {
  const { link, env, guestLink, signal } = session;
  let credential: string | null = null;
  if (guestLink !== null) {
    const redeemed = await redeemGuestLink(link, guestLink);
    if (redeemed) {
      saveGuestSession(link, redeemed, env);
      credential = redeemed.session;
    }
  }
  // A used or expired link leaves whatever session the tab already holds.
  credential ??= loadGuestSession(link, env);
  if (credential === null) return null;
  const opened = await (session.load ?? loadPublicApp)(link, credential, signal);
  if (opened.status === "sign_in") {
    clearGuestSession(link, env);
    return null;
  }
  if (opened.status === "ready") session.token.current = credential;
  return opened;
}

/** The app opened with a member's credential, which also authorizes its operations. */
async function withMemberCredential(
  session: PublicAppSession,
  credential: string,
  access: PublicAppAccess,
): Promise<LoadState> {
  const opened = await withToken(session, credential, access);
  if (opened.status === "ready" && session.operationToken) {
    session.operationToken.current = credential;
  }
  return opened;
}

/**
 * An organization app opened with a credential exchanged for this host's
 * Lodge session; without a session the member signs in on this page.
 */
async function openOrganizationApp(
  session: PublicAppSession,
  access: PublicAppAccess,
): Promise<LoadState> {
  const exchanged = await exchangeOrganizationSession(session.link);
  if (exchanged.status === "unavailable") return { status: "unavailable" };
  if (exchanged.status === "failed") return { status: "failed" };
  if (exchanged.status === "signed_out") return { status: "signed_out", reason: "required", access };
  return withMemberCredential(session, exchanged.credential, access);
}

/**
 * The app opened as the member this host's Lodge session belongs to, or
 * `null` when that session cannot open it: there is none, or its account is
 * not a member of the app's organization who may see the app.
 */
export async function openAsMember(
  session: PublicAppSession,
  access: PublicAppAccess,
): Promise<LoadState | null> {
  const exchanged = await exchangeOrganizationSession(session.link);
  if (exchanged.status === "failed") return { status: "failed" };
  if (exchanged.status !== "issued") return null;
  return withMemberCredential(session, exchanged.credential, access);
}

/** Open the app: with a returned token, the framing page's token, or none. */
export async function openPublicApp(session: PublicAppSession): Promise<LoadState> {
  const { link, env, returned, signal } = session;
  if (session.viewAs) {
    // The server answers as the viewed person; no one signs in.
    const viewed = await (session.load ?? loadPublicApp)(link, null, signal, session.viewAs);
    return viewed.status === "sign_in" ? { status: "failed" } : viewed;
  }
  const held = await openGuestApp(session);
  if (held) return held;
  if (returned.status === "token") {
    const opened = await (session.load ?? loadPublicApp)(link, returned.token, signal);
    if (opened.status !== "sign_in") {
      if (opened.status === "ready") session.token.current = returned.token;
      return opened;
    }
    return { status: "signed_out", reason: "rejected", access: opened.access };
  }
  const first = await (session.load ?? loadPublicApp)(link, null, signal);
  if (first.status === "ready" && first.manifest.access.mode === "link") {
    // Public code still opens anonymously. An existing Lodge session may
    // personalize its data and actions without asking a visitor to sign in.
    const exchanged = await exchangeOrganizationSession(link).catch(() => ({ status: "failed" as const }));
    if (signal.aborted) return { status: "loading" };
    if (exchanged.status === "issued") {
      session.token.current = exchanged.credential;
      if (session.operationToken) session.operationToken.current = exchanged.credential;
    }
    return first;
  }
  if (first.status !== "sign_in") return first;
  const { access } = first;
  if (access.mode === "organization") return openOrganizationApp(session, access);
  if (access.mode === "guest_link") {
    // A member of the app's organization signed in to Lodge here opens it as themselves.
    // Anything short of a credential leaves the guest's sign-in on screen.
    if (session.guestLink === null) {
      const exchanged = await exchangeOrganizationSession(link).catch(() => null);
      if (exchanged?.status === "issued") {
        const opened = await withMemberCredential(session, exchanged.credential, access);
        if (opened.status !== "signed_out") return opened;
      }
    }
    // The link the guest followed did not work, or there is none yet: they ask for one.
    return {
      status: "signed_out",
      reason: session.guestLink === null ? "required" : "rejected",
      access,
    };
  }
  if (returned.status === "rejected") return { status: "signed_out", reason: "rejected", access };
  const embed = session.embed(access);
  if (embed) return fromEmbed(session, embed, access);
  if (signal.aborted) return { status: "loading" };
  if (access.sign_in_url && !hasPendingSignIn(link, env)) {
    startSignInRedirect(link, access.sign_in_url, env);
    return { status: "loading" };
  }
  // A redirect already left and came back with nothing: wait for the user.
  clearPendingSignIn(link, env);
  return { status: "signed_out", reason: "required", access };
}

/** Sign in at the user's request (the signed-out state's button). */
export async function signInAgain(
  session: PublicAppSession,
  access: PublicAppAccess,
): Promise<LoadState> {
  if (access.mode === "organization" || access.mode === "link") {
    return openOrganizationApp(session, access);
  }
  const embed = session.embed(access);
  if (embed) return fromEmbed(session, embed, access);
  if (access.sign_in_url) {
    startSignInRedirect(session.link, access.sign_in_url, session.env);
    return { status: "loading" };
  }
  return { status: "signed_out", reason: "required", access };
}

/**
 * A fresh token after the server refused the current one, for the bridge.
 *
 * Framed, the parent page is asked. Otherwise the user is sent to sign in
 * again (the page unloads, so the promise never settles), at most once a
 * minute; past that the user is signed out and `onSignedOut` shows it.
 */
export async function refreshToken(
  session: PublicAppSession,
  access: PublicAppAccess,
  onSignedOut: () => void,
): Promise<string | null> {
  const member =
    access.mode === "organization" ||
    access.mode === "link" ||
    (access.mode === "guest_link" && isMemberCredential(session.token.current));
  if (member) {
    // A member's credential lives minutes; their Lodge session renews it.
    const exchanged = await exchangeOrganizationSession(session.link);
    if (session.signal.aborted) return null;
    session.token.current = exchanged.status === "issued" ? exchanged.credential : null;
    if (session.operationToken) session.operationToken.current = session.token.current;
    if (exchanged.status !== "issued") onSignedOut();
    return session.token.current;
  }
  if (access.mode === "guest_link") {
    // Use keeps a guest session alive on the server; refused, it ended, so they sign in again.
    clearGuestSession(session.link, session.env);
    session.token.current = null;
    onSignedOut();
    return null;
  }
  const embed = session.embed(access);
  if (embed) {
    const handed = await embed.request("refresh");
    session.token.current = handed;
    if (!handed) onSignedOut();
    return handed;
  }
  session.token.current = null;
  if (access.sign_in_url && claimRefreshRedirect(session.link, session.env)) {
    startSignInRedirect(session.link, access.sign_in_url, session.env);
    return new Promise<string | null>(() => undefined);
  }
  onSignedOut();
  return null;
}
