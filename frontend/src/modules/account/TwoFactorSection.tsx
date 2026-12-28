import { IconCheck, IconCopy } from "@tabler/icons-react";
import { type FormEvent, useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import {
  confirmMfaSetup,
  disableMfa,
  fetchMfaStatus,
  startMfaSetup,
  type MfaSetup,
  type MfaStatus,
} from "./mfaApi";

const QR_DATA_URL = /^data:image\/svg\+xml[;,]/;

/**
 * Self-service TOTP two-factor authentication enrollment and management.
 *
 * Setup shows the QR code, manual setup key, and ten single-use recovery codes
 * once; confirmation activates the login challenge immediately. Turning MFA off
 * requires both the current password and a live authenticator or recovery code.
 */
export function TwoFactorSection() {
  const { t: i18nT, formatDateTime } = useI18n();
  const [status, setStatus] = useState<MfaStatus | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [setup, setSetup] = useState<MfaSetup | null>(null);
  const [code, setCode] = useState("");
  const [disabling, setDisabling] = useState(false);
  const [disablePassword, setDisablePassword] = useState("");
  const [disableCode, setDisableCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState(false);
  const [copiedCodes, setCopiedCodes] = useState(false);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      setStatus(await fetchMfaStatus());
    } catch (error) {
      setLoadError(extractErrorMessage(error, ""));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function copyText(text: string, which: "key" | "codes") {
    try {
      await navigator.clipboard.writeText(text);
      if (which === "key") {
        setCopiedKey(true);
        window.setTimeout(() => setCopiedKey(false), 2000);
      } else {
        setCopiedCodes(true);
        window.setTimeout(() => setCopiedCodes(false), 2000);
      }
      toast.success(
        which === "key"
          ? i18nT("Setup key copied")
          : i18nT("Recovery codes copied"),
      );
    } catch {
      toast.error(i18nT("Could not copy to clipboard."));
    }
  }

  async function beginSetup() {
    setBusy(true);
    setFormError(null);
    try {
      const next = await startMfaSetup();
      setSetup(next);
      setCode("");
    } catch (error) {
      setFormError(
        extractErrorMessage(
          error,
          i18nT("Could not start two-factor setup."),
        ),
      );
    } finally {
      setBusy(false);
    }
  }

  async function confirmSetup(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setFormError(null);
    try {
      await confirmMfaSetup(code.trim());
      setSetup(null);
      setCode("");
      await load();
      toast.success(i18nT("Two-factor authentication enabled"));
    } catch (error) {
      setFormError(
        extractErrorMessage(
          error,
          i18nT("Invalid verification code. Try again."),
        ),
      );
    } finally {
      setBusy(false);
    }
  }

  async function submitDisable(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setFormError(null);
    try {
      await disableMfa(disablePassword, disableCode.trim());
      setDisabling(false);
      setDisablePassword("");
      setDisableCode("");
      await load();
      toast.success(i18nT("Two-factor authentication turned off"));
    } catch (error) {
      setFormError(
        extractErrorMessage(
          error,
          i18nT("Could not turn off two-factor authentication."),
        ),
      );
    } finally {
      setBusy(false);
    }
  }

  if (loadError !== null) {
    return (
      <section className="space-y-2">
        <h2 className="text-sm font-medium text-foreground">
          {i18nT("Two-factor authentication")}
        </h2>
        <p className="text-sm text-destructive">
          {loadError || i18nT("Could not load two-factor status.")}
        </p>
      </section>
    );
  }

  if (!status) {
    return (
      <section className="space-y-2">
        <h2 className="text-sm font-medium text-foreground">
          {i18nT("Two-factor authentication")}
        </h2>
        <p className="text-sm text-muted-foreground">{i18nT("Loading...")}</p>
      </section>
    );
  }

  return (
    <section className="space-y-4">
      <div className="space-y-1">
        <h2 className="text-sm font-medium text-foreground">
          {i18nT("Two-factor authentication")}
        </h2>
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "Require a 6-digit code from an authenticator app such as 1Password, Google Authenticator, or Microsoft Authenticator when signing in with a password.",
          )}
        </p>
      </div>

      {status.confirmed ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-border px-3 py-2.5 text-sm">
            <div className="space-y-0.5">
              <div className="font-medium text-foreground">
                {i18nT("Authenticator app active")}
              </div>
              <div className="text-xs text-muted-foreground">
                {i18nT("{value0} recovery codes remaining", {
                  value0: status.recovery_codes_remaining,
                })}
                {status.last_used_at
                  ? ` · ${i18nT("Last verified {value0}", {
                      value0: formatDateTime(status.last_used_at),
                    })}`
                  : ""}
              </div>
            </div>
            {!disabling && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setDisabling(true);
                  setFormError(null);
                }}
              >
                {i18nT("Turn off")}
              </Button>
            )}
          </div>

          {disabling && (
            <form onSubmit={submitDisable} className="space-y-3">
              <p className="text-xs text-muted-foreground">
                {i18nT(
                  "Enter your current password and a 6-digit authenticator code (or unused recovery code) to turn off two-factor authentication.",
                )}
              </p>
              <div className="grid gap-2 sm:grid-cols-2">
                <Input
                  type="password"
                  placeholder={i18nT("Current password")}
                  aria-label={i18nT("Current password")}
                  value={disablePassword}
                  onChange={(event) => setDisablePassword(event.target.value)}
                  autoComplete="current-password"
                  required
                />
                <Input
                  type="text"
                  placeholder={i18nT("6-digit or recovery code")}
                  aria-label={i18nT("6-digit or recovery code")}
                  value={disableCode}
                  onChange={(event) => setDisableCode(event.target.value)}
                  autoComplete="one-time-code"
                  required
                />
              </div>
              {formError && (
                <p className="text-xs text-destructive" role="alert">
                  {formError}
                </p>
              )}
              <div className="flex items-center gap-2">
                <Button
                  type="submit"
                  variant="destructive"
                  size="sm"
                  disabled={busy || !disablePassword || !disableCode.trim()}
                >
                  {busy ? i18nT("Turning off...") : i18nT("Confirm turn off")}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={busy}
                  onClick={() => {
                    setDisabling(false);
                    setDisablePassword("");
                    setDisableCode("");
                    setFormError(null);
                  }}
                >
                  {i18nT("Cancel")}
                </Button>
              </div>
            </form>
          )}
        </div>
      ) : setup ? (
        <div className="space-y-4">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
            {QR_DATA_URL.test(setup.qr_svg_data_url) && (
              <div className="w-fit rounded-md bg-white p-2.5">
                <img
                  src={setup.qr_svg_data_url}
                  alt={i18nT("QR code to add this account to an authenticator app")}
                  className="h-40 w-40"
                />
              </div>
            )}
            <div className="min-w-0 flex-1 space-y-3">
              <div className="space-y-1">
                <div className="text-xs font-medium text-foreground">
                  {i18nT("1. Scan the QR code or copy the setup key")}
                </div>
                <div className="flex items-center gap-2">
                  <code className="min-w-0 flex-1 truncate rounded border border-border bg-muted/50 px-2.5 py-1.5 font-mono text-xs text-foreground">
                    {setup.secret}
                  </code>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => void copyText(setup.secret, "key")}
                  >
                    {copiedKey ? (
                      <IconCheck className="h-3.5 w-3.5" />
                    ) : (
                      <IconCopy className="h-3.5 w-3.5" />
                    )}
                    <span className="ml-1.5">{i18nT("Copy key")}</span>
                  </Button>
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-foreground">
                    {i18nT("2. Save these recovery codes (shown once)")}
                  </span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() =>
                      void copyText(setup.recovery_codes.join("\n"), "codes")
                    }
                  >
                    {copiedCodes ? (
                      <IconCheck className="h-3.5 w-3.5" />
                    ) : (
                      <IconCopy className="h-3.5 w-3.5" />
                    )}
                    <span className="ml-1.5">{i18nT("Copy codes")}</span>
                  </Button>
                </div>
                <div className="grid grid-cols-2 gap-1 rounded border border-border bg-muted/30 p-2 font-mono text-xs text-foreground sm:grid-cols-5">
                  {setup.recovery_codes.map((recoveryCode) => (
                    <span key={recoveryCode} className="select-all">
                      {recoveryCode}
                    </span>
                  ))}
                </div>
              </div>
            </div>
          </div>

          <form onSubmit={confirmSetup} className="space-y-2">
            <label
              htmlFor="mfa-confirm-code"
              className="block text-xs font-medium text-foreground"
            >
              {i18nT("3. Enter the 6-digit code from your authenticator app")}
            </label>
            <div className="flex flex-wrap items-center gap-2">
              <Input
                id="mfa-confirm-code"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                placeholder="123456"
                value={code}
                onChange={(event) => setCode(event.target.value)}
                className="w-40 font-mono"
                maxLength={12}
                required
              />
              <Button
                type="submit"
                size="sm"
                disabled={busy || code.trim().length < 6}
              >
                {busy ? i18nT("Verifying...") : i18nT("Confirm and enable")}
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={busy}
                onClick={() => {
                  setSetup(null);
                  setCode("");
                  setFormError(null);
                }}
              >
                {i18nT("Cancel")}
              </Button>
            </div>
            {formError && (
              <p className="text-xs text-destructive" role="alert">
                {formError}
              </p>
            )}
          </form>
        </div>
      ) : (
        <div className="space-y-2">
          {formError && (
            <p className="text-xs text-destructive" role="alert">
              {formError}
            </p>
          )}
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy}
            onClick={() => void beginSetup()}
          >
            {busy
              ? i18nT("Starting setup...")
              : i18nT("Set up two-factor authentication")}
          </Button>
        </div>
      )}
    </section>
  );
}
