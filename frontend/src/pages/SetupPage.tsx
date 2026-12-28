import { type FormEvent, useEffect, useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { apiFetch, ApiRequestError } from "@/api/client";
import { Brand } from "@/components/Brand";
import { LocaleSelect } from "@/components/i18n/LocaleSelect";
import { FullScreenLoader } from "@/components/layout/FullScreenLoader";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { coreMessages, useI18n } from "@/lib/i18n";
import { useAuth } from "@/providers/AuthProvider";

interface SetupStatusResponse {
  needs_setup?: boolean;
}

export function SetupPage() {
  const { t, locale, setAnonymousLocale } = useI18n();
  const { user, loading, refresh } = useAuth();
  const navigate = useNavigate();
  // The link in the server log carries the code in the fragment, which the
  // browser never sends to a server or proxy.
  const linkCode =
    new URLSearchParams(useLocation().hash.slice(1)).get("code") ?? "";

  const [checkingStatus, setCheckingStatus] = useState(true);
  const [needsSetup, setNeedsSetup] = useState(false);
  const [setupCode, setSetupCode] = useState(linkCode);
  const [codeRefused, setCodeRefused] = useState(false);
  const [organizationName, setOrganizationName] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    fetch("/api/auth/setup/status", { cache: "no-store" })
      .then((res) => (res.ok ? (res.json() as Promise<SetupStatusResponse>) : null))
      .then((data) => {
        if (!active) return;
        setNeedsSetup(data?.needs_setup === true);
      })
      .catch(() => {
        if (!active) return;
        setNeedsSetup(false);
      })
      .finally(() => {
        if (active) setCheckingStatus(false);
      });
    return () => {
      active = false;
    };
  }, []);

  if (loading || checkingStatus) {
    return <FullScreenLoader />;
  }

  if (user) {
    return <Navigate to="/" replace />;
  }

  if (!needsSetup) {
    return <Navigate to="/login" replace />;
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await apiFetch("/auth/setup", {
        method: "POST",
        body: JSON.stringify({
          organization_name: organizationName.trim() || "My Organization",
          display_name: displayName.trim(),
          email: email.trim(),
          password,
          setup_code: setupCode.trim(),
        }),
      });
      await refresh();
      navigate("/", { replace: true });
    } catch (err) {
      if (err instanceof ApiRequestError) {
        setCodeRefused(err.status === 403);
        setError(err.message);
      } else {
        setError(t(coreMessages.unexpectedError));
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex h-screen flex-col items-center justify-center bg-background px-4">
      <Card className="w-full max-w-sm">
        <CardHeader className="items-center text-center">
          <Brand variant="stacked" className="mx-auto mb-2 h-28 w-auto" />
          <CardTitle className="text-lg">
            {t("Set up Lodge")}
          </CardTitle>
          <CardDescription>
            {t("Create the initial administrator account for this instance.")}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit} className="flex flex-col gap-3">
            {(!linkCode || codeRefused) && (
              <div className="flex flex-col gap-1">
                <Input
                  type="text"
                  placeholder={t("Setup code")}
                  aria-label={t("Setup code")}
                  value={setupCode}
                  onChange={(e) => setSetupCode(e.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                  required
                />
                <span className="text-xs text-muted-foreground">
                  {t(
                    "Lodge writes a setup link to its api server log when it starts. Open that link, or paste the code from the end of it.",
                  )}
                </span>
              </div>
            )}
            <Input
              type="text"
              placeholder={t("Organization name")}
              aria-label={t("Organization name")}
              value={organizationName}
              onChange={(e) => setOrganizationName(e.target.value)}
              autoComplete="organization"
              autoFocus
            />
            <Input
              type="text"
              placeholder={t("Your name")}
              aria-label={t("Your name")}
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              autoComplete="name"
              required
            />
            <Input
              type="email"
              placeholder={t(coreMessages.authEmail)}
              aria-label={t(coreMessages.authEmail)}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="email"
              required
            />
            <div className="flex flex-col gap-1">
              <Input
                type="password"
                placeholder={t(coreMessages.authPassword)}
                aria-label={t(coreMessages.authPassword)}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="new-password"
                minLength={12}
                required
              />
              <span className="text-xs text-muted-foreground">
                {t("At least 12 characters with mixed character types")}
              </span>
            </div>
            {error && <p className="text-sm text-destructive">{error}</p>}
            <Button type="submit" disabled={submitting} className="w-full">
              {submitting ? t("Creating account...") : t("Create admin account")}
            </Button>
          </form>
        </CardContent>
      </Card>
      <LocaleSelect
        className="mt-4 rounded border border-border bg-background px-2 py-1 text-xs"
        value={locale}
        onChange={setAnonymousLocale}
      />
    </div>
  );
}
