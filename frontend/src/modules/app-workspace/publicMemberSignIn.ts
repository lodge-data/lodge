/**
 * Signing a member of the app's organization in to Lodge from the app's own
 * page, so they never leave it for Lodge's sign-in screen.
 *
 * The page posts the member's email and password to Lodge's ordinary sign-in
 * route on this host, then a six-digit code when their account asks for one.
 * Lodge sets its session cookies exactly as its own sign-in page would; the
 * page then exchanges that session for a credential to this one app
 * (`publicOrganizationSignIn.ts`). A deployment that signs members in through
 * its identity provider sends them there and straight back to the app.
 */

import { BASE_URL } from "@/api/client";

export type MemberSignIn =
  /** Lodge's session cookies are set on this host. */
  | { status: "signed_in" }
  /** The account asks for a code; `challenge` proves the password step. */
  | { status: "code_required"; challenge: string }
  /** The account must set a new password on Lodge's own page first. */
  | { status: "password_change" }
  /** Lodge refused, in its own words when it gave them. */
  | { status: "refused"; message: string | null }
  | { status: "failed" };

/** Members sign in through the deployment's identity provider, named when it has a name. */
export interface MemberSso {
  provider: string | null;
}

async function post(path: string, body: unknown): Promise<Response> {
  return fetch(`${BASE_URL}${path}`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(body),
  });
}

async function refusalMessage(response: Response): Promise<string | null> {
  const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
  return typeof body?.detail === "string" ? body.detail : null;
}

async function answer(response: Response): Promise<MemberSignIn> {
  if (response.status >= 400 && response.status < 500) {
    return { status: "refused", message: await refusalMessage(response) };
  }
  if (!response.ok) return { status: "failed" };
  const body = (await response.json().catch(() => null)) as {
    mfa_required?: unknown;
    challenge_token?: unknown;
    force_password_change?: unknown;
  } | null;
  if (body === null) return { status: "failed" };
  if (body.mfa_required === true) {
    return typeof body.challenge_token === "string"
      ? { status: "code_required", challenge: body.challenge_token }
      : { status: "failed" };
  }
  return body.force_password_change === true
    ? { status: "password_change" }
    : { status: "signed_in" };
}

/** Lodge's password sign-in, on this host. */
export async function signInWithPassword(
  email: string,
  password: string,
): Promise<MemberSignIn> {
  return answer(await post("/auth/login", { email, password }));
}

/** The code step of a sign-in whose account asks for one. */
export async function verifySignInCode(
  challenge: string,
  code: string,
): Promise<MemberSignIn> {
  return answer(await post("/auth/mfa/verify", { challenge_token: challenge, code }));
}

/** How this deployment signs members in: its identity provider, or `null` for a password. */
export async function memberSso(): Promise<MemberSso | null> {
  const response = await fetch(`${BASE_URL}/auth/oidc/config`, {
    credentials: "same-origin",
    headers: { Accept: "application/json" },
  });
  if (!response.ok) throw new Error(`sign-in configuration answered ${response.status}`);
  const config = (await response.json()) as {
    oidc_enabled?: unknown;
    provider_name?: unknown;
  };
  if (config.oidc_enabled !== true) return null;
  return {
    provider: typeof config.provider_name === "string" ? config.provider_name : null,
  };
}

/** The identity provider's sign-in, returning to this app. */
export function memberSsoUrl(link: string): string {
  return `${BASE_URL}/auth/oidc/authorize?${new URLSearchParams({ next: `/a/${link}` })}`;
}

/** End the member's Lodge session on this host. */
export async function signOutMember(): Promise<void> {
  const response = await post("/auth/logout", {});
  if (!response.ok && response.status !== 401) {
    throw new Error(`sign-out answered ${response.status}`);
  }
}
