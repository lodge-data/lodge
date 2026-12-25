import { apiFetch } from "@/api/client";

export type ReauthMethod = "password" | "google" | "microsoft";

export interface PendingEmailChange {
  new_email: string;
  expires_at: string;
  requested_by_administrator: boolean;
}

export interface EmailChangeStatus {
  email: string;
  /** How the person confirms it is them; null when only an administrator can start a change. */
  reauth_method: ReauthMethod | null;
  /** Why this account's email cannot change at all. */
  refusal: string | null;
  pending: PendingEmailChange | null;
}

/** Stable codes the confirm link can fail with (`backend/core/auth/email_change.py`). */
export type ConfirmFailure =
  "invalid" | "used" | "withdrawn" | "expired" | "taken" | "not_changeable";

export const ACCOUNT_SETTINGS_PATH = "/settings/account";

export function fetchEmailChangeStatus(): Promise<EmailChangeStatus> {
  return apiFetch<EmailChangeStatus>("/auth/email-change");
}

export function requestEmailChange(body: {
  new_email: string;
  current_password?: string;
  reauth_token?: string;
}): Promise<EmailChangeStatus> {
  return apiFetch<EmailChangeStatus>("/auth/email-change", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function cancelEmailChange(): Promise<void> {
  return apiFetch<void>("/auth/email-change", { method: "DELETE" });
}

export function confirmEmailChange(token: string): Promise<{ email: string }> {
  return apiFetch<{ email: string }>("/auth/email-change/confirm", {
    method: "POST",
    body: JSON.stringify({ token }),
  });
}

export function startMemberEmailChange(
  userId: string,
  newEmail: string,
): Promise<{ new_email: string; expires_at: string }> {
  return apiFetch(`/admin/users/${userId}/email-change`, {
    method: "POST",
    body: JSON.stringify({ new_email: newEmail }),
  });
}

/**
 * The provider sign-in that confirms it is you. It starts only from a live
 * Lodge session and always returns to account settings, with a short-lived
 * proof in the fragment or a `reauth_error` in the query.
 */
export function reauthUrl(provider: "google" | "microsoft"): string {
  return `/api/auth/${provider}/authorize?intent=reauth`;
}

function fragmentParam(hash: string, key: string): string | null {
  return new URLSearchParams(hash.replace(/^#/, "")).get(key);
}

/** The proof a provider sign-in returned with, if the fragment carries one. */
export function reauthProofFromHash(hash: string): string | null {
  return fragmentParam(hash, "reauth");
}

/** The single-use token a confirmation link carries in its fragment. */
export function confirmTokenFromHash(hash: string): string | null {
  return fragmentParam(hash, "token");
}
