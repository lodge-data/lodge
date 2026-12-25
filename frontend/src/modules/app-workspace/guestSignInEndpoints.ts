/**
 * Where the guest sign-in card sends each step.
 *
 * The card is the same on a hosted app's page and on an organization's Apps
 * page; only the routes differ. On an app's page each step goes to that app
 * (`/public-apps/{link}/guest/...`) and the session it issues is that app's. On
 * the Apps page each step goes to the organization
 * (`/public-apps/guest-apps/{org}/...`), and a session is issued for the app
 * the guest's sign-in lands on, which the answer names.
 */

import { BASE_URL } from "@/api/client";
import {
  continueAt,
  continueWithEmail,
  markResetIntent,
  passwordSessionAt,
  signInWithPassword,
  type ContinueResult,
  type PasswordSignInFields,
  type PasswordSignInResult,
} from "./publicGuestPassword";
import {
  isHostedLink,
  parseGuestSession,
  requestGuestLink,
  requestGuestLinkAt,
  saveGuestSession,
  startGuestGoogleSignIn,
  type GuestSession,
  type LinkRequestResult,
} from "./publicGuestSignIn";
import { memberSsoUrl } from "./publicMemberSignIn";
import type { SignInEnvironment } from "./publicAppSignIn";

type Env = Pick<SignInEnvironment, "navigate" | "keep" | "now">;

export interface GuestSignInEndpoints {
  continueWithEmail: (email: string) => Promise<ContinueResult>;
  /** A password sign-in; once signed in, the session is already kept. */
  signInWithPassword: (fields: PasswordSignInFields) => Promise<PasswordSignInResult>;
  /** "Forgot password?": email a sign-in link. */
  requestLink: (email: string) => Promise<LinkRequestResult>;
  startGoogle: () => void;
  /** Where a member signs in through the deployment's identity provider. */
  memberSsoUrl: () => string;
}

/** The card on one hosted app's page. */
export function appGuestEndpoints(link: string, env: Env): GuestSignInEndpoints {
  return {
    continueWithEmail: (email) => continueWithEmail(link, email),
    signInWithPassword: async (fields) => {
      const answer = await signInWithPassword(link, fields);
      if (answer.status === "signed_in") saveGuestSession(link, answer.session, env);
      return answer;
    },
    requestLink: (email) => {
      // The emailed link opens the password panel, so a new one can be chosen.
      markResetIntent(link, env);
      return requestGuestLink(link, email);
    },
    startGoogle: () => startGuestGoogleSignIn(link, env),
    memberSsoUrl: () => memberSsoUrl(link),
  };
}

/** An organization's routes on its Apps page. */
export function appsPageRoute(organization: string, path: string): string {
  return `${BASE_URL}/public-apps/guest-apps/${encodeURIComponent(organization)}/${path}`;
}

/** An Apps page password answer: the session, and the app it is for. */
export function parseAppsPageSession(
  body: unknown,
): { session: GuestSession; link: string } | null {
  const session = parseGuestSession(body);
  const link = (body as { link?: unknown } | null)?.link;
  return session && typeof link === "string" && isHostedLink(link)
    ? { session, link }
    : null;
}

/** The card on an organization's Apps page. */
export function appsPageGuestEndpoints(organization: string, env: Env): GuestSignInEndpoints {
  const route = (path: string) => appsPageRoute(organization, path);
  return {
    continueWithEmail: (email) => continueAt(route("continue"), email),
    signInWithPassword: async (fields) => {
      const answer = await passwordSessionAt(route("password-session"), fields);
      if (answer.status !== "answered") return answer;
      const issued = parseAppsPageSession(answer.body);
      if (!issued) return { status: "failed" };
      saveGuestSession(issued.link, issued.session, env);
      return { status: "signed_in", session: issued.session };
    },
    requestLink: (email) => requestGuestLinkAt(route("sign-in-link"), email),
    startGoogle: () => env.navigate(route("google")),
    memberSsoUrl: () =>
      `${BASE_URL}/auth/oidc/authorize?${new URLSearchParams({ next: "/apps" })}`,
  };
}
