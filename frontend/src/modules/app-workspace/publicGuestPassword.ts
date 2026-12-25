/**
 * A hosted app's guest signing in with their own password and authenticator.
 *
 * The sign-in card asks everyone for an email first (`continueWithEmail`).
 * The server answers alike for every address, and after answering emails a
 * link to an invited guest with no password yet: their first sign-in is by
 * that link or Google (`publicGuestSignIn.ts`). Signed in, they may choose a
 * password and pair an authenticator app; the server stages the change and
 * makes it live only when the guest types a code from that authenticator. From
 * then on they sign in with the password, then a code.
 *
 * "Forgot password" emails the usual sign-in link and remembers, for a short
 * while, that the guest wants to reset: the page that link opens offers the
 * reset at once. This browser never keeps the address, password or a code.
 * Every request omits cookies and sends no credential in the address.
 */

import { guestEndpoint, parseGuestSession, type GuestSession } from "./publicGuestSignIn";
import { readStored, writeStored, type SignInEnvironment } from "./publicAppSignIn";

const RESET_PREFIX = "lodge.public-app-guest-reset:";
const OFFER_DISMISSED_PREFIX = "lodge.public-app-guest-password-offer:";
/** How long a "Forgot password" waits for its emailed link to be opened. */
export const RESET_INTENT_MS = 30 * 60 * 1000;
/** How long "Not now" keeps the password offer away. */
export const OFFER_SNOOZE_MS = 30 * 24 * 60 * 60 * 1000;

type Keep = Pick<SignInEnvironment, "keep">;
type KeepNow = Pick<SignInEnvironment, "keep" | "now">;

const read = (env: Keep, key: string) => readStored(env.keep, key);
const write = (env: Keep, key: string, value: string | null) => writeStored(env.keep, key, value);

function stillWithin(env: KeepNow, key: string, span: number): boolean {
  const at = Number(read(env, key));
  return Number.isFinite(at) && at > 0 && env.now() - at < span;
}

/** The guest asked for a link to reset their password. */
export function markResetIntent(link: string, env: KeepNow): void {
  write(env, RESET_PREFIX + link, String(env.now()));
}

/** Whether a reset was asked for recently; reading it clears it. */
export function takeResetIntent(link: string, env: KeepNow): boolean {
  const wanted = stillWithin(env, RESET_PREFIX + link, RESET_INTENT_MS);
  write(env, RESET_PREFIX + link, null);
  return wanted;
}

export function dismissPasswordOffer(link: string, env: KeepNow): void {
  write(env, OFFER_DISMISSED_PREFIX + link, String(env.now()));
}

export function passwordOfferDismissed(link: string, env: KeepNow): boolean {
  return stillWithin(env, OFFER_DISMISSED_PREFIX + link, OFFER_SNOOZE_MS);
}

export interface PasswordSignInFields {
  email: string;
  password: string;
  /** A 6-digit authenticator code or a recovery code; empty for the password step. */
  code: string;
}

type Limited = { status: "limited"; retryAfterSeconds: number };

export type PasswordSignInResult =
  | { status: "signed_in"; session: GuestSession }
  /** The password is right; send it again with a code. */
  | { status: "code_required" }
  /** Wrong email, password or code, or no such guest: the server does not say which. */
  | { status: "refused" }
  | Limited
  | { status: "failed" };

type Fetch = typeof fetch;
const browserFetch: Fetch = (input, init) => fetch(input, init);

function limited(response: Response): Limited {
  const after = Number(response.headers.get("Retry-After"));
  return { status: "limited", retryAfterSeconds: Number.isFinite(after) ? after : 60 };
}

async function refusalCode(response: Response): Promise<unknown> {
  const body = (await response.json().catch(() => null)) as { detail?: { code?: unknown } } | null;
  return body?.detail?.code;
}

export type ContinueResult = { status: "accepted" } | Limited | { status: "failed" };

/**
 * The card's email step. The server answers alike for every address, so the
 * card always goes on to the password step; a guest with no password yet finds
 * a sign-in link in their email instead.
 */
export async function continueWithEmail(
  link: string,
  email: string,
  fetchImpl: Fetch = browserFetch,
): Promise<ContinueResult> {
  return continueAt(guestEndpoint(link, "continue"), email, fetchImpl);
}

/** The email step at any route that answers like an app's: an organization's Apps page too. */
export async function continueAt(
  url: string,
  email: string,
  fetchImpl: Fetch = browserFetch,
): Promise<ContinueResult> {
  try {
    const response = await fetchImpl(url, {
      method: "POST",
      credentials: "omit",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ email: email.trim() }),
    });
    if (response.status === 429) return limited(response);
    return response.status === 202 ? { status: "accepted" } : { status: "failed" };
  } catch {
    return { status: "failed" };
  }
}

export async function signInWithPassword(
  link: string,
  fields: PasswordSignInFields,
  fetchImpl: Fetch = browserFetch,
): Promise<PasswordSignInResult> {
  const answer = await passwordSessionAt(guestEndpoint(link, "password-session"), fields, fetchImpl);
  if (answer.status !== "answered") return answer;
  const session = parseGuestSession(answer.body);
  return session ? { status: "signed_in", session } : { status: "failed" };
}

/**
 * A password sign-in at any route that answers like an app's; a session
 * answer is handed back unread, for the caller to parse.
 */
export async function passwordSessionAt(
  url: string,
  fields: PasswordSignInFields,
  fetchImpl: Fetch = browserFetch,
): Promise<Exclude<PasswordSignInResult, { status: "signed_in" }> | { status: "answered"; body: unknown }> {
  try {
    const response = await fetchImpl(url, {
      method: "POST",
      credentials: "omit",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({
        email: fields.email.trim(),
        password: fields.password,
        code: fields.code.trim(),
      }),
    });
    if (response.status === 401) {
      return (await refusalCode(response)) === "code_required"
        ? { status: "code_required" }
        : { status: "refused" };
    }
    if (response.status === 429) return limited(response);
    if (!response.ok) return { status: "failed" };
    return { status: "answered", body: await response.json() };
  } catch {
    return { status: "failed" };
  }
}

export interface CredentialStatus {
  passwordSet: boolean;
  /** The session began by an emailed link or Google moments ago. */
  canReset: boolean;
}

function bearer(session: string): Record<string, string> {
  return { Authorization: `Bearer ${session}`, Accept: "application/json" };
}

/** `null` when the status could not be read, or the session is not a guest's. */
export async function readCredentialStatus(
  link: string,
  session: string,
  fetchImpl: Fetch = browserFetch,
): Promise<CredentialStatus | null> {
  try {
    const response = await fetchImpl(guestEndpoint(link, "credentials"), {
      credentials: "omit",
      headers: bearer(session),
    });
    if (!response.ok) return null;
    const body = (await response.json()) as { password_set?: unknown; can_reset?: unknown };
    return typeof body.password_set === "boolean" && typeof body.can_reset === "boolean"
      ? { passwordSet: body.password_set, canReset: body.can_reset }
      : null;
  } catch {
    return null;
  }
}

export type ChangeKind = "set" | "changed" | "reset";

export interface AuthenticatorSetup {
  secret: string;
  provisioningUri: string;
  qrSvgDataUrl: string;
}

export interface StartedChange {
  kind: ChangeKind;
  /** A new authenticator to add, or `null` when the current one is kept. */
  authenticator: AuthenticatorSetup | null;
  recoveryCodes: string[] | null;
}

export type ChangeStarted = ({ status: "started" } & StartedChange) | Refusal;

const QR_DATA_URL = /^data:image\/svg\+xml[;,]/;

function authenticatorFrom(value: unknown): AuthenticatorSetup | null {
  if (typeof value !== "object" || value === null) return null;
  const item = value as Record<string, unknown>;
  return typeof item.secret === "string" &&
    typeof item.provisioning_uri === "string" &&
    item.provisioning_uri.startsWith("otpauth://") &&
    typeof item.qr_svg_data_url === "string" &&
    QR_DATA_URL.test(item.qr_svg_data_url)
    ? {
        secret: item.secret,
        provisioningUri: item.provisioning_uri,
        qrSvgDataUrl: item.qr_svg_data_url,
      }
    : null;
}

type Refusal = { status: "refused"; code: string; message: string } | { status: "failed" };

/**
 * POST to one of the signed-in guest's credential routes: the parsed answer,
 * or the server's refusal in words to show the guest.
 */
async function postCredential(
  link: string,
  session: string,
  path: string,
  body: unknown,
  fetchImpl: Fetch,
): Promise<{ status: "ok"; body: Record<string, unknown> } | Refusal> {
  try {
    const response = await fetchImpl(guestEndpoint(link, path), {
      method: "POST",
      credentials: "omit",
      headers: { ...bearer(session), "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (response.ok) {
      return { status: "ok", body: (await response.json()) as Record<string, unknown> };
    }
    const refused = (await response.json().catch(() => null)) as {
      detail?: { code?: unknown; message?: unknown };
    } | null;
    const { code, message } = refused?.detail ?? {};
    return typeof code === "string" && typeof message === "string"
      ? { status: "refused", code, message }
      : { status: "failed" };
  } catch {
    return { status: "failed" };
  }
}

function isKind(value: unknown): value is ChangeKind {
  return value === "set" || value === "changed" || value === "reset";
}

export async function startCredentialChange(
  link: string,
  session: string,
  fields: { password: string; currentPassword: string | null },
  fetchImpl: Fetch = browserFetch,
): Promise<ChangeStarted> {
  const answer = await postCredential(
    link,
    session,
    "credentials",
    {
      password: fields.password,
      ...(fields.currentPassword ? { current_password: fields.currentPassword } : {}),
    },
    fetchImpl,
  );
  if (answer.status !== "ok") return answer;
  const { body } = answer;
  if (!isKind(body.kind)) return { status: "failed" };
  const authenticator = authenticatorFrom(body.authenticator);
  const codes = Array.isArray(body.recovery_codes)
    ? body.recovery_codes.filter((code): code is string => typeof code === "string")
    : null;
  // A new authenticator always comes with new recovery codes.
  if (body.kind !== "changed" && (authenticator === null || !codes?.length)) {
    return { status: "failed" };
  }
  return { status: "started", kind: body.kind, authenticator, recoveryCodes: codes };
}

export type ChangeConfirmed =
  | { status: "confirmed"; kind: ChangeKind; sessionsEnded: number }
  | Refusal;

export async function confirmCredentialChange(
  link: string,
  session: string,
  code: string,
  fetchImpl: Fetch = browserFetch,
): Promise<ChangeConfirmed> {
  const answer = await postCredential(
    link,
    session,
    "credentials/confirm",
    { code: code.trim() },
    fetchImpl,
  );
  if (answer.status !== "ok") return answer;
  const { kind, sessions_ended: ended } = answer.body;
  return isKind(kind) && typeof ended === "number"
    ? { status: "confirmed", kind, sessionsEnded: ended }
    : { status: "failed" };
}
