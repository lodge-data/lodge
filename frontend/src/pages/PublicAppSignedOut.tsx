/**
 * What a hosted app shows a person it cannot open for yet, other than a
 * guest_link app's card (`PublicAppGuestSignIn.tsx`): an organization app's
 * member sign-in, a signed-in guest who may not read, and everyone else asked
 * to sign in the way the app's access allows.
 */

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import type { PublicAppAccess } from "@/modules/app-workspace/publicAppSignIn";
import type { SignedOutReason } from "./publicAppSession";
import { MemberSignIn, type MemberOpened } from "./PublicAppMemberSignIn";
import { SIGN_IN_BUTTON_CLASS, SignInCard } from "./PublicAppSignInCard";

/** An app only members of its organization open, signed in on its own page. */
export function OrganizationSignIn({
  link,
  access,
  reason,
  navigate,
  onSignedIn,
}: {
  link: string;
  access: PublicAppAccess;
  reason: SignedOutReason;
  navigate: (url: string) => void;
  onSignedIn: () => Promise<MemberOpened>;
}) {
  const { t: i18nT } = useI18n();
  return (
    <SignInCard
      access={access}
      line={
        reason === "expired"
          ? i18nT("Your session ended. Sign in again.")
          : i18nT("Sign in with your Lodge account to use this app.")
      }
    >
      <MemberSignIn link={link} onSignedIn={onSignedIn} navigate={navigate} />
    </SignInCard>
  );
}

export function GuestRefused({ message }: { message: string }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
      <p className="max-w-md text-sm text-foreground" role="alert">
        {message}
      </p>
    </div>
  );
}

export function SignedOut({
  reason,
  access,
  onSignIn,
}: {
  reason: SignedOutReason;
  access: PublicAppAccess;
  onSignIn: () => void;
}) {
  const { t: i18nT } = useI18n();
  const embedded = window.parent !== window;
  const canSignIn =
    access.mode === "organization" ||
    Boolean(access.sign_in_url) ||
    (embedded && access.embed_origins.length > 0);
  const message =
    reason === "rejected"
      ? i18nT("Sign-in did not work for this app. Try again, or contact the app's owner.")
      : reason === "expired"
        ? i18nT("Your session ended. Sign in again to keep using this app.")
        : i18nT("Sign in to use this app.");
  return (
    <SignInCard access={access} line={message}>
      {canSignIn ? (
        <Button type="button" className={SIGN_IN_BUTTON_CLASS} onClick={onSignIn}>
          {reason === "rejected" ? i18nT("Try again") : i18nT("Sign in")}
        </Button>
      ) : (
        <p className="text-center text-xs text-muted-foreground">
          {i18nT("Open this app from the site that provides it to sign in.")}
        </p>
      )}
    </SignInCard>
  );
}
