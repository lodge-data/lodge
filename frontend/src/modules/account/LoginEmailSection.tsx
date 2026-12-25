import { IconBrandGoogle, IconBrandWindows } from "@tabler/icons-react";
import { type FormEvent, useCallback, useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import {
  cancelEmailChange,
  fetchEmailChangeStatus,
  reauthProofFromHash,
  reauthUrl,
  requestEmailChange,
  type EmailChangeStatus,
} from "./emailChangeApi";

const PROVIDER_LABEL = { google: "Google", microsoft: "Microsoft" } as const;

/**
 * The account's login email, the pending change, and the form to start one.
 *
 * A password account confirms with its password. An account that signs in
 * only with Google or Microsoft signs in there again and returns here with a
 * single-use proof in the URL fragment, which this section takes out of the
 * address bar right away and spends on the next request. A refused sign-in
 * returns with `reauth_error` in the query instead.
 */
export function LoginEmailSection() {
  const { t: i18nT, formatDateTime } = useI18n();
  const location = useLocation();
  const navigate = useNavigate();
  const [status, setStatus] = useState<EmailChangeStatus | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [newEmail, setNewEmail] = useState("");
  const [password, setPassword] = useState("");
  const [proof, setProof] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [reauthRefused, setReauthRefused] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      setStatus(await fetchEmailChangeStatus());
    } catch (error) {
      // An empty message falls back to the translated line where it renders.
      setLoadError(extractErrorMessage(error, ""));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const returned = reauthProofFromHash(location.hash);
    const refused = new URLSearchParams(location.search).get("reauth_error");
    if (!returned && !refused) return;
    setProof(returned);
    setReauthRefused(refused);
    navigate({ pathname: location.pathname }, { replace: true });
  }, [location.hash, location.pathname, location.search, navigate]);

  async function confirmWithProvider(provider: "google" | "microsoft") {
    setBusy(true);
    setReauthRefused(null);
    try {
      // Any read refreshes an expired session first: the provider sign-in
      // starts only from a live one.
      await fetchEmailChangeStatus();
      window.location.assign(reauthUrl(provider));
    } catch (error) {
      setFormError(
        extractErrorMessage(error, i18nT("Could not start the sign-in.")),
      );
      setBusy(false);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!status?.reauth_method) return;
    setBusy(true);
    setFormError(null);
    try {
      const next = await requestEmailChange({
        new_email: newEmail.trim(),
        ...(status.reauth_method === "password"
          ? { current_password: password }
          : { reauth_token: proof ?? "" }),
      });
      setStatus(next);
      setNewEmail("");
      setPassword("");
      setProof(null);
      toast.success(
        i18nT("Confirmation link sent to {value0}", {
          value0: next.pending?.new_email ?? newEmail.trim(),
        }),
      );
    } catch (error) {
      setFormError(
        extractErrorMessage(error, i18nT("Could not start the email change.")),
      );
      if (status.reauth_method !== "password") setProof(null);
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    setBusy(true);
    try {
      await cancelEmailChange();
      toast.success(i18nT("Email change cancelled"));
      setStatus((current) => current && { ...current, pending: null });
    } catch (error) {
      toast.error(
        extractErrorMessage(error, i18nT("Could not cancel the email change.")),
      );
    } finally {
      setBusy(false);
    }
  }

  if (loadError !== null) {
    return (
      <p className="text-sm text-destructive">
        {loadError || i18nT("Could not load your login email.")}
      </p>
    );
  }
  if (!status) {
    return (
      <p className="text-sm text-muted-foreground">{i18nT("Loading...")}</p>
    );
  }

  const method = status.reauth_method;
  const provider =
    method === "google" || method === "microsoft" ? method : null;
  const ProviderIcon =
    provider === "google" ? IconBrandGoogle : IconBrandWindows;
  const pendingValues = status.pending && {
    value0: status.pending.new_email,
    value1: formatDateTime(status.pending.expires_at, {
      dateStyle: "medium",
      timeStyle: "short",
    }),
  };

  return (
    <section className="space-y-3" aria-labelledby="login-email-heading">
      <div>
        <h2 id="login-email-heading" className="text-sm font-medium">
          {i18nT("Login email")}
        </h2>
        <p
          className="text-sm text-foreground"
          data-testid="login-email-current"
        >
          {status.email}
        </p>
      </div>

      {status.pending && pendingValues && (
        <div
          className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-muted/40 px-3 py-2"
          data-testid="login-email-pending"
        >
          <p className="min-w-0 text-xs text-muted-foreground">
            {status.pending.requested_by_administrator
              ? i18nT(
                  "An administrator asked to change it to {value0}. It changes when that address opens the link sent to it, before {value1}.",
                  pendingValues,
                )
              : i18nT(
                  "Waiting for {value0} to open the link sent to it, before {value1}.",
                  pendingValues,
                )}
          </p>
          <Button
            size="xs"
            variant="outline"
            disabled={busy}
            onClick={() => void cancel()}
          >
            {i18nT("Cancel change")}
          </Button>
        </div>
      )}

      {status.refusal ? (
        <p className="text-xs text-muted-foreground">{status.refusal}</p>
      ) : method === null ? (
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "This account cannot confirm it is you here. Ask an administrator of your organization to send the change.",
          )}
        </p>
      ) : provider && !proof ? (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "To change it, first sign in again with {value0} to confirm it is you.",
                { value0: PROVIDER_LABEL[provider] },
              )}
            </p>
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => void confirmWithProvider(provider)}
            >
              <ProviderIcon size={14} />
              {i18nT("Confirm with {value0}", {
                value0: PROVIDER_LABEL[provider],
              })}
            </Button>
          </div>
          {(reauthRefused || formError) && (
            <p className="text-xs text-destructive" role="alert">
              {formError ??
                (reauthRefused?.endsWith("_reauth_mismatch")
                  ? i18nT(
                      "That {value0} account is not the one signed in to Lodge here. Use the account you sign in with.",
                      { value0: PROVIDER_LABEL[provider] },
                    )
                  : i18nT("Could not confirm it is you. Try again."))}
            </p>
          )}
        </div>
      ) : (
        <form onSubmit={submit} className="space-y-2" noValidate>
          {provider && (
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Signed in again. Enter the new address within 10 minutes.",
              )}
            </p>
          )}
          <Input
            type="email"
            aria-label={i18nT("New login email")}
            placeholder={i18nT("New login email")}
            value={newEmail}
            onChange={(event) => setNewEmail(event.target.value)}
            autoComplete="email"
            required
            disabled={busy}
          />
          {method === "password" && (
            <Input
              type="password"
              aria-label={i18nT("Current password")}
              placeholder={i18nT("Current password")}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              required
              disabled={busy}
            />
          )}
          {formError && (
            <p className="text-xs text-destructive" role="alert">
              {formError}
            </p>
          )}
          <div className="flex items-center justify-between gap-2">
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "We email a link to the new address. Your login email changes when you open it, and every device is signed out.",
              )}
            </p>
            <Button
              type="submit"
              size="sm"
              disabled={
                busy || !newEmail.trim() || (method === "password" && !password)
              }
            >
              {busy ? i18nT("Sending...") : i18nT("Send link")}
            </Button>
          </div>
        </form>
      )}
    </section>
  );
}
