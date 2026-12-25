import { defineText, type LocalizedText } from "@/lib/i18n";

/** Fixed text for each Sign in with Microsoft refusal the server reports by
 * code. The login page and the Microsoft Marketplace landing page both show
 * these, so a crafted link cannot put its own words on either page. */
export const MICROSOFT_SIGNIN_REFUSALS: Record<string, LocalizedText> = {
  email_unverified: defineText(
    "Microsoft did not confirm this account's email address. Sign in with your Lodge password instead.",
  ),
  no_account: defineText(
    "There is no Lodge account for this Microsoft account, and new accounts cannot be created here. Ask your administrator for an invitation.",
  ),
  other_provider: defineText(
    "This account signs in through your organization's single sign-on.",
  ),
  organization_sso: defineText(
    "Your organization signs in through its own single sign-on.",
  ),
  two_step_enabled: defineText(
    "This account uses two-step verification. Sign in with your Lodge password.",
  ),
  user_deactivated: defineText("This Lodge account is deactivated."),
  expired: defineText("This sign-in expired. Start again."),
  canceled: defineText("The Microsoft sign-in was canceled."),
  unreachable: defineText(
    "Microsoft could not be reached. Try again in a few minutes.",
  ),
  signup_unavailable: defineText(
    "Lodge could not create your workspace right now. Try again in a few minutes.",
  ),
  signup_refused: defineText(
    "Lodge could not create a workspace for this account. Contact Lodge support for help.",
  ),
  signup_rate_limited: defineText(
    "Too many new workspaces were created from this network. Try again in an hour.",
  ),
};

/** Fixed text for each Continue with Google refusal the server reports by
 * code, for the same reason. */
export const GOOGLE_SIGNIN_REFUSALS: Record<string, LocalizedText> = {
  email_unverified: defineText(
    "Google did not confirm this account's email address. Sign in with your Lodge password instead.",
  ),
  email_not_owned: defineText(
    "This email already has a Lodge account. Sign in with your Lodge password, or use a Google account your organization manages.",
  ),
  no_account: defineText(
    "There is no Lodge account for this Google account, and new accounts cannot be created here. Ask your administrator for an invitation.",
  ),
  other_provider: defineText(
    "This account signs in through your organization's single sign-on.",
  ),
  organization_sso: defineText(
    "Your organization signs in through its own single sign-on.",
  ),
  two_step_enabled: defineText(
    "This account uses two-step verification. Sign in with your Lodge password.",
  ),
  user_deactivated: defineText("This Lodge account is deactivated."),
  expired: defineText("This sign-in expired. Start again."),
  canceled: defineText("The Google sign-in was canceled."),
  unreachable: defineText(
    "Google could not be reached. Try again in a few minutes.",
  ),
  signup_unavailable: defineText(
    "Lodge could not create your workspace right now. Try again in a few minutes.",
  ),
  signup_refused: defineText(
    "Lodge could not create a workspace for this account. Contact Lodge support for help.",
  ),
  signup_rate_limited: defineText(
    "Too many new workspaces were created from this network. Try again in an hour.",
  ),
};

/** The login page reports provider refusals as ``<provider>_<code>``. */
const SIGNIN_ERRORS: Record<string, LocalizedText> = Object.fromEntries([
  ...Object.entries(MICROSOFT_SIGNIN_REFUSALS).map(([code, text]) => [
    `microsoft_${code}`,
    text,
  ]),
  ...Object.entries(GOOGLE_SIGNIN_REFUSALS).map(([code, text]) => [
    `google_${code}`,
    text,
  ]),
]);

const MICROSOFT_FALLBACK = defineText(
  "Sign in with Microsoft did not complete. Try again.",
);
const GOOGLE_FALLBACK = defineText(
  "Continue with Google did not complete. Try again.",
);
const SIGNIN_FALLBACK = defineText("Sign-in did not complete. Try again.");

/** The fixed text for a ``signin_error`` code from the login page's address,
 * or null when there is none. An unknown code gets its provider's generic
 * line, never the code's own words. */
export function signinErrorText(code: string | null): LocalizedText | null {
  if (!code) return null;
  if (Object.hasOwn(SIGNIN_ERRORS, code)) return SIGNIN_ERRORS[code];
  if (code.startsWith("google_")) return GOOGLE_FALLBACK;
  if (code.startsWith("microsoft_")) return MICROSOFT_FALLBACK;
  return SIGNIN_FALLBACK;
}
