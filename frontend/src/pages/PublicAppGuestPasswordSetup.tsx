/**
 * A signed-in guest chooses a password and pairs an authenticator app.
 *
 * Shown over the hosted app: offered once after a link or Google sign-in to a
 * guest without a password (they may say "Not now"), opened at once by the
 * link a "Forgot password?" sent, and from the corner's key button any time.
 * Three steps: the password, then the authenticator (QR code, key and
 * recovery codes, shown once) and a code proving it, then done. Changing a
 * password the guest still knows keeps their authenticator and only asks for a
 * code from it. Nothing here is stored in the browser.
 *
 * The panel is drawn inside the app page, not in a portal, so it wears the
 * app's light or dark theme.
 */

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { IconKey } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { Card, CardDescription } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import {
  confirmCredentialChange,
  dismissPasswordOffer,
  startCredentialChange,
  type ChangeKind,
  type CredentialStatus,
  type StartedChange,
} from "@/modules/app-workspace/publicGuestPassword";
import type { SignInEnvironment } from "@/modules/app-workspace/publicAppSignIn";
import { CopyBlock } from "@/modules/setup/CopyBlock";
import { SIGN_IN_BUTTON_CLASS } from "./PublicAppSignInCard";

/** Why the panel opened. */
export type SetupIntent = "offer" | "reset" | "manage";

type Step =
  | { step: "intro" }
  | { step: "password" }
  | ({ step: "authenticator" } & StartedChange)
  | { step: "done"; kind: ChangeKind; sessionsEnded: number };

export function GuestPasswordSetup({
  link,
  credential,
  status,
  intent,
  env,
  onClose,
}: {
  link: string;
  /** The guest's own session credential. */
  credential: string;
  status: CredentialStatus;
  intent: SetupIntent;
  env: Pick<SignInEnvironment, "keep" | "now">;
  /** Close the panel; `changed` when a new password was made live. */
  onClose: (changed: boolean) => void;
}) {
  const { t: i18nT } = useI18n();
  const [step, setStep] = useState<Step>(() =>
    intent === "offer" ? { step: "intro" } : { step: "password" },
  );

  const changed = step.step === "done";
  const close = () => onClose(changed);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose(changed);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, changed]);

  const notNow = () => {
    dismissPasswordOffer(link, env);
    close();
  };

  const title =
    step.step === "done"
      ? i18nT("You are all set")
      : intent === "reset"
        ? i18nT("Choose a new password")
        : status.passwordSet
          ? i18nT("Change your password")
          : i18nT("Sign in faster next time");

  let body: ReactNode;
  if (step.step === "intro") {
    body = (
      <div className="flex flex-col gap-3">
        <p className="text-sm text-muted-foreground">
          {i18nT(
            "Choose a password and add this app to an authenticator app. Next time, sign in with your email, password and a code, with no email to wait for.",
          )}
        </p>
        <Button type="button" className={SIGN_IN_BUTTON_CLASS} onClick={() => setStep({ step: "password" })}>
          <IconKey aria-hidden="true" />
          {i18nT("Set a password")}
        </Button>
        <Button type="button" variant="ghost" className={SIGN_IN_BUTTON_CLASS} onClick={notNow}>
          {i18nT("Not now")}
        </Button>
      </div>
    );
  } else if (step.step === "password") {
    body = (
      <PasswordStep
        link={link}
        credential={credential}
        needsCurrent={status.passwordSet && !status.canReset}
        onStarted={(started) => setStep({ step: "authenticator", ...started })}
        onCancel={close}
      />
    );
  } else if (step.step === "authenticator") {
    body = (
      <AuthenticatorStep
        link={link}
        credential={credential}
        authenticator={step.authenticator}
        recoveryCodes={step.recoveryCodes}
        onConfirmed={(kind, sessionsEnded) => setStep({ step: "done", kind, sessionsEnded })}
        onCancel={close}
      />
    );
  } else {
    body = (
      <div className="flex flex-col gap-3">
        <p className="text-sm text-muted-foreground" role="status">
          {step.kind === "changed"
            ? i18nT("Your password is changed.")
            : i18nT("Your password and authenticator are set.")}{" "}
          {i18nT("Next time, sign in with your email, password and a code from your authenticator app.")}
        </p>
        {step.sessionsEnded > 0 ? (
          <p className="text-sm text-muted-foreground">
            {i18nT("You were signed out everywhere else.")}
          </p>
        ) : null}
        <Button type="button" className={SIGN_IN_BUTTON_CLASS} onClick={close}>
          {i18nT("Done")}
        </Button>
      </div>
    );
  }

  return (
    <div
      className="absolute inset-0 z-20 flex justify-center overflow-y-auto bg-background/70 px-4 py-8 backdrop-blur-sm sm:items-center"
      role="dialog"
      aria-modal="true"
      aria-labelledby="guest-password-title"
    >
      <Card className="h-fit w-full max-w-sm gap-4 px-6 sm:p-8">
        <header className="flex flex-col gap-1">
          <h2 id="guest-password-title" className="text-lg font-semibold leading-tight text-foreground">
            {title}
          </h2>
          {step.step === "password" ? (
            <CardDescription>{i18nT("A short sentence you will remember works well.")}</CardDescription>
          ) : null}
        </header>
        {body}
      </Card>
    </div>
  );
}

function PasswordStep({
  link,
  credential,
  needsCurrent,
  onStarted,
  onCancel,
}: {
  link: string;
  credential: string;
  needsCurrent: boolean;
  onStarted: (started: StartedChange) => void;
  onCancel: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [current, setCurrent] = useState("");
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const first = useRef<HTMLInputElement>(null);
  useEffect(() => first.current?.focus(), []);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    // The server applies the password rules and says which one failed.
    if (password !== repeat) {
      setError(i18nT("The two passwords do not match."));
      return;
    }
    setBusy(true);
    setError(null);
    void startCredentialChange(link, credential, {
      password,
      currentPassword: needsCurrent ? current : null,
    }).then((result) => {
      setBusy(false);
      if (result.status === "started") {
        onStarted(result);
      } else if (result.status === "refused") {
        setError(result.message);
      } else {
        setError(i18nT("Your password could not be saved. Try again shortly."));
      }
    });
  };

  return (
    <form onSubmit={submit} className="flex flex-col gap-2">
      {needsCurrent ? (
        <>
          <label className="text-xs text-muted-foreground" htmlFor="guest-current-password">
            {i18nT("Current password")}
          </label>
          <Input
            ref={first}
            id="guest-current-password"
            type="password"
            autoComplete="current-password"
            required
            value={current}
            onChange={(event) => setCurrent(event.target.value)}
            disabled={busy}
          />
        </>
      ) : null}
      <label className="text-xs text-muted-foreground" htmlFor="guest-new-password">
        {i18nT("New password")}
      </label>
      <Input
        ref={needsCurrent ? undefined : first}
        id="guest-new-password"
        type="password"
        autoComplete="new-password"
        required
        value={password}
        onChange={(event) => setPassword(event.target.value)}
        disabled={busy}
      />
      <label className="text-xs text-muted-foreground" htmlFor="guest-repeat-password">
        {i18nT("Type it again")}
      </label>
      <Input
        id="guest-repeat-password"
        type="password"
        autoComplete="new-password"
        required
        value={repeat}
        onChange={(event) => setRepeat(event.target.value)}
        disabled={busy}
      />
      {error ? (
        <p className="text-xs text-destructive" role="alert">
          {error}
        </p>
      ) : null}
      <Button type="submit" className={SIGN_IN_BUTTON_CLASS} disabled={busy}>
        {busy ? i18nT("Saving") : i18nT("Continue")}
      </Button>
      <Button type="button" variant="ghost" className={SIGN_IN_BUTTON_CLASS} onClick={onCancel}>
        {i18nT("Cancel")}
      </Button>
    </form>
  );
}

function AuthenticatorStep({
  link,
  credential,
  authenticator,
  recoveryCodes,
  onConfirmed,
  onCancel,
}: {
  link: string;
  credential: string;
  authenticator: StartedChange["authenticator"];
  recoveryCodes: StartedChange["recoveryCodes"];
  onConfirmed: (kind: ChangeKind, sessionsEnded: number) => void;
  onCancel: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (busy || !code.trim()) return;
    setBusy(true);
    setError(null);
    void confirmCredentialChange(link, credential, code).then((result) => {
      setBusy(false);
      setCode("");
      if (result.status === "confirmed") onConfirmed(result.kind, result.sessionsEnded);
      else if (result.status === "refused") setError(result.message);
      else setError(i18nT("The code could not be checked. Try again shortly."));
    });
  };

  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      {authenticator ? (
        <>
          <p className="text-sm text-muted-foreground">
            {i18nT(
              "Scan this code with an authenticator app such as Google Authenticator, Microsoft Authenticator or 1Password.",
            )}
          </p>
          <img
            src={authenticator.qrSvgDataUrl}
            alt={i18nT("QR code to add this app to an authenticator app")}
            className="mx-auto h-44 w-44 rounded-md bg-white p-1"
            draggable={false}
          />
          <div className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground">
              {i18nT("Or enter this key by hand")}
            </span>
            <CopyBlock text={authenticator.secret} label={i18nT("Authenticator key")} />
            <Button asChild size="sm" variant="outline" className="self-start">
              <a href={authenticator.provisioningUri}>{i18nT("Open in authenticator app")}</a>
            </Button>
          </div>
        </>
      ) : (
        <p className="text-sm text-muted-foreground">
          {i18nT("Your authenticator app stays the same.")}
        </p>
      )}
      {recoveryCodes?.length ? (
        <div className="flex flex-col gap-1">
          <span className="text-xs text-muted-foreground">
            {i18nT(
              "Recovery codes: each signs you in once if you lose your authenticator. Save them somewhere safe. They are not shown again.",
            )}
          </span>
          <CopyBlock text={recoveryCodes.join("\n")} label={i18nT("Recovery codes")} />
        </div>
      ) : null}
      <label className="text-xs text-muted-foreground" htmlFor="guest-setup-code">
        {i18nT("Enter the 6-digit code your authenticator app shows")}
      </label>
      <Input
        id="guest-setup-code"
        inputMode="numeric"
        autoComplete="one-time-code"
        required
        maxLength={32}
        value={code}
        onChange={(event) => setCode(event.target.value)}
        disabled={busy}
      />
      {error ? (
        <p className="text-xs text-destructive" role="alert">
          {error}
        </p>
      ) : null}
      <Button type="submit" className={SIGN_IN_BUTTON_CLASS} disabled={busy}>
        {busy ? i18nT("Checking") : i18nT("Turn on password sign-in")}
      </Button>
      <Button type="button" variant="ghost" className={SIGN_IN_BUTTON_CLASS} onClick={onCancel}>
        {i18nT("Cancel")}
      </Button>
    </form>
  );
}
