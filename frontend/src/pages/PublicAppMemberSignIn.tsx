/**
 * A member of the app's organization signing in with their Lodge account on
 * the app's own page, in the app's look, without leaving for Lodge's sign-in
 * screen.
 *
 * The deployment's identity provider, when it signs members in, takes them
 * there and straight back to the app. Otherwise they give their email and
 * password here, then a code when their account asks for one. Once Lodge has
 * signed them in, the page opens the app as them; an account that is not a
 * member who may see the app is told so here.
 */

import { useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import { SIGN_IN_BUTTON_CLASS } from "./PublicAppSignInCard";
import {
  memberSso,
  memberSsoUrl,
  signInWithPassword,
  verifySignInCode,
  type MemberSignIn as MemberSignInResult,
  type MemberSso,
} from "@/modules/app-workspace/publicMemberSignIn";

/** What opening the app as the newly signed-in member came to. */
export type MemberOpened = "opened" | "not_member" | "failed";

type Config =
  | { status: "loading" }
  | { status: "ready"; sso: MemberSso | null }
  | { status: "failed" };

type Notice =
  | "refused"
  | "failed"
  | "not_member"
  | "password_change"
  | null;

export function MemberSignIn({
  link,
  onSignedIn,
  navigate,
}: {
  link: string;
  /** Open the app as the member Lodge just signed in. */
  onSignedIn: () => Promise<MemberOpened>;
  navigate: (url: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const [config, setConfig] = useState<Config>({ status: "loading" });
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [challenge, setChallenge] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const [refusal, setRefusal] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    memberSso()
      .then((sso) => {
        if (active) setConfig({ status: "ready", sso });
      })
      .catch(() => {
        if (active) setConfig({ status: "failed" });
      });
    return () => {
      active = false;
    };
  }, []);

  const settle = async (result: MemberSignInResult) => {
    if (result.status === "code_required") {
      setChallenge(result.challenge);
      setCode("");
      return;
    }
    if (result.status === "refused") {
      setRefusal(result.message);
      setNotice("refused");
      return;
    }
    if (result.status === "failed" || result.status === "password_change") {
      setNotice(result.status);
      return;
    }
    const opened = await onSignedIn();
    if (opened !== "opened") setNotice(opened);
  };

  const run = (step: () => Promise<MemberSignInResult>) => (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setNotice(null);
    step()
      .then(settle)
      .catch(() => setNotice("failed"))
      .finally(() => setBusy(false));
  };

  const message =
    notice === "refused"
      ? refusal ?? i18nT("That email and password did not work.")
      : notice === "not_member"
        ? i18nT("This Lodge account cannot open this app. Sign in with your work account, or as a guest.")
        : notice === "password_change"
          ? i18nT("Your Lodge account needs a new password before it can open this app.")
          : notice === "failed"
            ? i18nT("Sign-in did not finish. Try again shortly.")
            : null;

  if (config.status === "loading") {
    return (
      <p className="text-xs text-muted-foreground" role="status">
        {i18nT("Loading sign-in")}
      </p>
    );
  }
  if (config.status === "failed") {
    return (
      <p className="text-xs text-destructive" role="alert">
        {i18nT("Sign-in could not be loaded. Refresh and try again.")}
      </p>
    );
  }

  const feedback = message ? (
    <p className="text-left text-xs text-destructive" role="alert">
      {message}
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

  if (config.sso) {
    return (
      <div className="flex flex-col gap-2">
        <Button type="button" className={SIGN_IN_BUTTON_CLASS} onClick={() => navigate(memberSsoUrl(link))}>
          {config.sso.provider
            ? i18nT("Sign in with {provider}", { provider: config.sso.provider })
            : i18nT("Sign in with single sign-on")}
        </Button>
        {feedback}
      </div>
    );
  }

  if (challenge !== null) {
    return (
      <form
        className="flex flex-col gap-2"
        onSubmit={run(() => verifySignInCode(challenge, code.trim()))}
      >
        <label className="text-left text-xs text-muted-foreground" htmlFor="member-code">
          {i18nT("The code from your authenticator app")}
        </label>
        <Input
          id="member-code"
          inputMode="numeric"
          autoComplete="one-time-code"
          required
          autoFocus
          value={code}
          onChange={(event) => setCode(event.target.value)}
          disabled={busy}
        />
        <Button type="submit" className={SIGN_IN_BUTTON_CLASS} disabled={busy}>
          {busy ? i18nT("Checking") : i18nT("Continue")}
        </Button>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          onClick={() => {
            setChallenge(null);
            setPassword("");
            setNotice(null);
          }}
          disabled={busy}
        >
          {i18nT("Start over")}
        </Button>
        {feedback}
      </form>
    );
  }

  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={run(() => signInWithPassword(email.trim(), password))}
    >
      <label className="text-left text-xs text-muted-foreground" htmlFor="member-email">
        {i18nT("Work email")}
      </label>
      <Input
        id="member-email"
        type="email"
        autoComplete="username"
        required
        value={email}
        onChange={(event) => setEmail(event.target.value)}
        disabled={busy}
      />
      <label className="text-left text-xs text-muted-foreground" htmlFor="member-password">
        {i18nT("Password")}
      </label>
      <Input
        id="member-password"
        type="password"
        autoComplete="current-password"
        required
        value={password}
        onChange={(event) => setPassword(event.target.value)}
        disabled={busy}
      />
      <Button type="submit" className={SIGN_IN_BUTTON_CLASS} disabled={busy}>
        {busy ? i18nT("Signing in") : i18nT("Sign in")}
      </Button>
      {feedback}
    </form>
  );
}
