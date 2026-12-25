/**
 * The sign-in card of a guest_link app's page, and of an organization's Apps
 * page (the same card; `endpoints` says where each step goes).
 *
 * `GuestSignIn` is one card for guests and members of the app's organization
 * alike: "Sign in with Google" when the app's tenant has a Google client (and
 * the deployment's own identity provider when members sign in through one),
 * then one email field. Continue answers the same for every address, so the
 * card never tells who is invited or who has a Lodge account: it always goes
 * on to a password, and an invited guest with no password yet finds a sign-in
 * link in their email instead. The password is tried as the guest's own, then
 * as a Lodge member's (Lodge's ordinary sign-in, with its own lockout and
 * code), and a code is asked for next when that account has one. "Forgot
 * password?" emails the guest the usual link, which lets them choose a new
 * one. Every refusal reads the same.
 */

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { IconArrowLeft, IconLock } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import type { GuestGoogleOutcome } from "@/modules/app-workspace/publicGuestSignIn";
import type { GuestSignInEndpoints } from "@/modules/app-workspace/guestSignInEndpoints";
import {
  memberSso,
  signInWithPassword as memberPasswordSignIn,
  verifySignInCode,
  type MemberSso,
} from "@/modules/app-workspace/publicMemberSignIn";
import type {
  PublicAppAccess,
  SignInEnvironment,
} from "@/modules/app-workspace/publicAppSignIn";
import type { SignedOutReason } from "./publicAppSession";
import type { MemberOpened } from "./PublicAppMemberSignIn";
import {
  GoogleSignInButton,
  SIGN_IN_BUTTON_CLASS,
  SignInCard,
  SignInDivider,
} from "./PublicAppSignInCard";

type Step =
  | { step: "email" }
  | { step: "password" }
  /** The password was a guest's; `who` says whose code to ask for. */
  | { step: "code"; who: "guest" }
  | { step: "code"; who: "member"; challenge: string }
  /** "Forgot password?" sent the guest a link. */
  | { step: "sent" };

type Notice =
  | "refused"
  | "code_refused"
  | "limited"
  | "failed"
  | "not_member"
  | "password_change"
  | null;

export function GuestSignIn({
  access,
  reason,
  googleOutcome,
  env,
  onMemberSignedIn,
  onPasswordSignedIn,
  endpoints,
  place = "app",
}: {
  access: PublicAppAccess;
  reason: SignedOutReason;
  /** Why a Google sign-in just came back without signing the guest in. */
  googleOutcome: GuestGoogleOutcome | null;
  env: Pick<SignInEnvironment, "navigate" | "keep" | "now">;
  /** Open the app as a member of its organization Lodge just signed in. */
  onMemberSignedIn: () => Promise<MemberOpened>;
  /** Open the app with the guest session a password sign-in just saved. */
  onPasswordSignedIn: () => void;
  /** Where each step goes: `appGuestEndpoints` on an app's page. */
  endpoints: GuestSignInEndpoints;
  /** `apps_page` on an organization's Apps page. */
  place?: "app" | "apps_page";
}) {
  const { t: i18nT } = useI18n();
  const [step, setStep] = useState<Step>({ step: "email" });
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const [leaving, setLeaving] = useState(false);
  const [sso, setSso] = useState<MemberSso | null>(null);

  useEffect(() => {
    let active = true;
    // Without it members still sign in with their password; nothing to show.
    memberSso()
      .then((found) => {
        if (active) setSso(found);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);

  const startOver = () => {
    setStep({ step: "email" });
    setPassword("");
    setCode("");
    setNotice(null);
  };

  /** Run one step; a thrown error reads as "unavailable", never as a refusal. */
  const run = (work: () => Promise<void>) => (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setNotice(null);
    work()
      .catch(() => setNotice("failed"))
      .finally(() => setBusy(false));
  };

  const openAsMember = async () => {
    const opened = await onMemberSignedIn();
    if (opened !== "opened") setNotice(opened);
  };

  const submitEmail = run(async () => {
    const answer = await endpoints.continueWithEmail(email);
    if (answer.status === "accepted") setStep({ step: "password" });
    else setNotice(answer.status);
  });

  const submitPassword = run(async () => {
    const asGuest = await endpoints.signInWithPassword({ email, password, code: "" });
    if (asGuest.status === "code_required") {
      setStep({ step: "code", who: "guest" });
      return;
    }
    if (asGuest.status === "limited" || asGuest.status === "failed") {
      setNotice(asGuest.status);
      return;
    }
    // Not a guest's password: try it as a Lodge member's, under Lodge's own rules.
    const asMember = await memberPasswordSignIn(email.trim(), password);
    if (asMember.status === "code_required") {
      setStep({ step: "code", who: "member", challenge: asMember.challenge });
    } else if (asMember.status === "signed_in") {
      setPassword("");
      await openAsMember();
    } else {
      setPassword("");
      // Lodge's own words could tell a member from a guest; every refusal reads alike.
      setNotice(asMember.status === "refused" ? "refused" : asMember.status);
    }
  });

  const submitCode = run(async () => {
    if (step.step !== "code") return;
    if (step.who === "guest") {
      const answer = await endpoints.signInWithPassword({ email, password, code });
      setCode("");
      if (answer.status === "signed_in") {
        setPassword("");
        onPasswordSignedIn();
      } else {
        setNotice(answer.status === "refused" || answer.status === "code_required" ? "code_refused" : answer.status);
      }
      return;
    }
    const answer = await verifySignInCode(step.challenge, code.trim());
    setCode("");
    if (answer.status === "signed_in") {
      setPassword("");
      await openAsMember();
    } else if (answer.status === "refused") {
      setNotice("code_refused");
    } else {
      setNotice(answer.status === "code_required" ? "code_refused" : answer.status);
    }
  });

  const forgotPassword = () => {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    void endpoints.requestLink(email.trim())
      .then((result) => {
        if (result === "accepted") setStep({ step: "sent" });
        else setNotice("failed");
      })
      .finally(() => setBusy(false));
  };

  const heading =
    googleOutcome === "not_invited"
      ? place === "apps_page"
        ? i18nT("That Google account has no apps here. Use the address you were invited at.")
        : i18nT("That Google account is not invited to this app. Use the address you were invited at.")
      : googleOutcome === "failed"
        ? i18nT("Google sign-in did not finish. Try again.")
        : reason === "rejected"
          ? i18nT("That sign-in link did not work. It may have been used or expired.")
          : reason === "expired"
            ? i18nT("Your session ended. Sign in again.")
            : place === "apps_page"
              ? i18nT("Sign in to see your apps.")
              : i18nT("Sign in to use this app.");

  const problem =
    notice === "refused"
      ? i18nT("That email and password do not match.")
      : notice === "code_refused"
        ? i18nT("That code did not work. Try the newest code, or a recovery code.")
        : notice === "limited"
          ? i18nT("Too many tries. Wait a few minutes and try again.")
          : notice === "not_member"
            ? i18nT("This account cannot open this app.")
            : notice === "password_change"
              ? i18nT("Your Lodge account needs a new password before it can open this app.")
              : notice === "failed"
                ? i18nT("Sign-in is unavailable right now. Try again shortly.")
                : null;
  const feedback = problem ? (
    <p className="text-xs text-destructive" role="alert">
      {problem}
      {notice === "password_change" ? (
        <>
          {" "}
          <a className="underline" href="/change-password">
            {i18nT("Set a new password")}
          </a>
        </>
      ) : null}
    </p>
  ) : null;

  let body: ReactNode;
  if (step.step === "sent") {
    body = (
      <div className="flex flex-col gap-3">
        <p className="text-center text-sm text-muted-foreground" role="status">
          {i18nT(
            "If this address can sign in here, a sign-in link is on its way. Open it on this device to choose a new password.",
          )}
        </p>
        <BackButton onClick={startOver} label={i18nT("Back to sign in")} />
      </div>
    );
  } else if (step.step === "email") {
    const providers = access.google_sign_in || sso;
    body = (
      <div className="flex flex-col gap-4">
        {providers ? (
          <>
            <div className="flex flex-col gap-2">
              {access.google_sign_in ? (
                <GoogleSignInButton
                  onClick={() => {
                    setLeaving(true);
                    endpoints.startGoogle();
                  }}
                  busy={leaving}
                />
              ) : null}
              {sso ? (
                <Button
                  type="button"
                  variant="outline"
                  className={SIGN_IN_BUTTON_CLASS}
                  onClick={() => env.navigate(endpoints.memberSsoUrl())}
                >
                  {sso.provider
                    ? i18nT("Sign in with {provider}", { provider: sso.provider })
                    : i18nT("Sign in with single sign-on")}
                </Button>
              ) : null}
            </div>
            <SignInDivider label={i18nT("or")} />
          </>
        ) : null}
        <form onSubmit={submitEmail} className="flex flex-col gap-2">
          <label className="text-xs text-muted-foreground" htmlFor="sign-in-email">
            {i18nT("Email")}
          </label>
          <Input
            id="sign-in-email"
            type="email"
            autoComplete="username"
            required
            maxLength={320}
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            disabled={busy}
          />
          <Button type="submit" className={SIGN_IN_BUTTON_CLASS} disabled={busy}>
            {busy ? i18nT("Checking") : i18nT("Continue")}
          </Button>
          {feedback}
        </form>
      </div>
    );
  } else if (step.step === "password") {
    body = (
      <form onSubmit={submitPassword} className="flex flex-col gap-2">
        <SignedInAs email={email} />
        <div className="flex items-baseline justify-between gap-2">
          <label className="text-xs text-muted-foreground" htmlFor="sign-in-password">
            {i18nT("Password")}
          </label>
          <button
            type="button"
            className="text-xs text-muted-foreground underline-offset-4 hover:text-foreground hover:underline focus-visible:outline-2 focus-visible:outline-ring"
            onClick={forgotPassword}
            disabled={busy}
          >
            {i18nT("Forgot password?")}
          </button>
        </div>
        <Input
          id="sign-in-password"
          type="password"
          autoComplete="current-password"
          required
          autoFocus
          maxLength={256}
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          disabled={busy}
        />
        <Button type="submit" className={SIGN_IN_BUTTON_CLASS} disabled={busy}>
          <IconLock aria-hidden="true" />
          {busy ? i18nT("Signing in") : i18nT("Sign in")}
        </Button>
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "No password yet? If you were invited, a sign-in link is on its way to this address.",
          )}
        </p>
        {feedback}
        <BackButton onClick={startOver} label={i18nT("Use a different email")} />
      </form>
    );
  } else {
    body = (
      <form onSubmit={submitCode} className="flex flex-col gap-2">
        <SignedInAs email={email} />
        <label className="text-xs text-muted-foreground" htmlFor="sign-in-code">
          {i18nT("Code from your authenticator app")}
        </label>
        <Input
          id="sign-in-code"
          inputMode="numeric"
          autoComplete="one-time-code"
          required
          autoFocus
          maxLength={32}
          value={code}
          onChange={(event) => setCode(event.target.value)}
          disabled={busy}
        />
        <Button type="submit" className={SIGN_IN_BUTTON_CLASS} disabled={busy}>
          {busy ? i18nT("Checking") : i18nT("Continue")}
        </Button>
        {step.who === "guest" ? (
          <p className="text-xs text-muted-foreground">
            {i18nT("Lost your authenticator? Enter one of your recovery codes instead.")}
          </p>
        ) : null}
        {feedback}
        <BackButton onClick={startOver} label={i18nT("Start over")} />
      </form>
    );
  }

  return (
    <SignInCard access={access} line={heading} lineTone={googleOutcome ? "alert" : "status"}>
      {body}
    </SignInCard>
  );
}

/** The address being signed in, kept for password managers. */
function SignedInAs({ email }: { email: string }) {
  const { t: i18nT } = useI18n();
  return (
    <Input
      type="email"
      autoComplete="username"
      aria-label={i18nT("Email")}
      readOnly
      value={email}
      className="bg-muted text-muted-foreground"
    />
  );
}

function BackButton({ onClick, label }: { onClick: () => void; label: string }) {
  return (
    <Button type="button" size="sm" variant="ghost" onClick={onClick}>
      <IconArrowLeft aria-hidden="true" />
      {label}
    </Button>
  );
}
