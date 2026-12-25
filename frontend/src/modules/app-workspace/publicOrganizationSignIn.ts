/**
 * Signing an organization member in to a hosted app with their Lodge account.
 *
 * An app in `organization` mode is read by members of its own organization as
 * themselves. The hosted page never sends the Lodge session to the app's public
 * routes. Instead it asks Lodge, on this same host and with the session cookie,
 * for a credential that is valid for this one app, this member and this host,
 * for a few minutes. It keeps that credential in memory only and asks again
 * when it stops working, which succeeds for as long as the Lodge session does.
 *
 * Without a Lodge session the member signs in on the app's own page
 * (`publicMemberSignIn.ts`), which never leaves it for Lodge's sign-in screen.
 */

import { BASE_URL } from "@/api/client";

const CREDENTIAL = /^lov_[A-Za-z0-9_-]{40,64}$/;

export type OrganizationExchange =
  | { status: "issued"; credential: string }
  /** No usable Lodge session on this host: the member signs in. */
  | { status: "signed_out" }
  /** The app is not available to this member (or not to anyone). */
  | { status: "unavailable" }
  | { status: "failed" };

async function requestCredential(link: string): Promise<Response> {
  return fetch(`${BASE_URL}/public-app-sessions`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ link }),
  });
}

async function refreshLodgeSession(): Promise<boolean> {
  const response = await fetch(`${BASE_URL}/auth/refresh`, {
    method: "POST",
    credentials: "same-origin",
  });
  return response.ok;
}

/** A credential for this app in exchange for the Lodge session on this host. */
export async function exchangeOrganizationSession(
  link: string,
): Promise<OrganizationExchange> {
  let response = await requestCredential(link);
  // The access cookie lives minutes; the refresh cookie renews it once.
  if (response.status === 401 && (await refreshLodgeSession())) {
    response = await requestCredential(link);
  }
  if (response.status === 401) return { status: "signed_out" };
  if (response.status === 404 || response.status === 403)
    return { status: "unavailable" };
  if (!response.ok) return { status: "failed" };
  const body = (await response.json().catch(() => null)) as {
    credential?: unknown;
  } | null;
  const credential = body?.credential;
  if (typeof credential !== "string" || !CREDENTIAL.test(credential)) {
    return { status: "failed" };
  }
  return { status: "issued", credential };
}

/** Whether `credential` is a member's credential (not a guest's session). */
export function isMemberCredential(credential: string | null): boolean {
  return credential !== null && CREDENTIAL.test(credential);
}
