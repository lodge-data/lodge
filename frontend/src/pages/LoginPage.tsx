import { type FormEvent, useEffect, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "@/providers/AuthProvider";
import { useBrandingState } from "@/hooks/useBranding";
import { needsFullPageLoad, safeReturnPath } from "@/lib/returnPath";
import { landingTarget } from "@/lib/customDomainLanding";
import { Brand } from "@/components/Brand";
import { FullScreenLoader } from "@/components/layout/FullScreenLoader";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { ApiRequestError } from "@/api/client";
import { defineSourceText, coreMessages, useI18n } from "@/lib/i18n";
import { LocaleSelect } from "@/components/i18n/LocaleSelect";
import { useAgentSignupLink } from "@/pages/agentSignupLink";
import { signinErrorText } from "@/pages/signinRefusals";
import { ORGANIZATION_DELETED_NOTICE } from "@/modules/enterprise/admin/organizationDeletion";
import { GoogleSignInButton } from "@/components/GoogleSignInButton";
import { MicrosoftSignInButton } from "@/components/MicrosoftSignInButton";

interface OIDCConfig {
  oidc_enabled: boolean;
  provider_name: string | null;
  microsoft_enabled: boolean;
  google_enabled: boolean;
}

const OIDC_CONFIG_DEDUPE_MS = 10_000;

let oidcConfigRequest: Promise<OIDCConfig> | null = null;
let oidcConfigSnapshot: { config: OIDCConfig; storedAt: number } | null = null;

function fetchOidcConfig(): Promise<OIDCConfig> {
  if (oidcConfigSnapshot) {
    const age = Date.now() - oidcConfigSnapshot.storedAt;
    if (age <= OIDC_CONFIG_DEDUPE_MS)
      return Promise.resolve(oidcConfigSnapshot.config);
  }
  if (oidcConfigRequest) return oidcConfigRequest;
  oidcConfigRequest = fetch("/api/auth/oidc/config")
    .then((res) => {
      if (!res.ok) {
        throw new Error(
          defineSourceText("OIDC config request failed with status {value0}", {
            value0: res.status,
          }),
        );
      }
      return res.json() as Promise<OIDCConfig>;
    })
    .then((config) => {
      oidcConfigSnapshot = { config, storedAt: Date.now() };
      return config;
    })
    .finally(() => {
      oidcConfigRequest = null;
    });
  return oidcConfigRequest;
}

function LogoWithFallback({ src, alt }: { src: string; alt: string }) {
  const [failed, setFailed] = useState(false);
  if (failed)
    return <Brand variant="stacked" className="mx-auto mb-2 h-28 w-auto" />;
  return (
    <img
      src={src}
      alt={alt}
      className="mx-auto mb-2 h-28 w-auto object-contain"
      onError={() => setFailed(true)}
    />
  );
}

/**
 * Where sign-in leads: the requested path, else the app a custom domain's
 * root opens, else Lodge's home.
 */
function signInDestination(
  requested: string | null,
  rootLanding: string | null,
): string {
  if (requested && requested !== "/") return requested;
  return rootLanding ?? "/";
}

/** Hosted app pages are a separate page load, not a route of this app. */
function FullPageRedirect({ to }: { to: string }) {
  useEffect(() => {
    window.location.replace(to);
  }, [to]);
  return <FullScreenLoader />;
}

export function LoginPage() {
  const { t: i18nT } = useI18n();
  const { user, loading, login, verifyMfa } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const { locale, setAnonymousLocale, t } = useI18n();
  const loginState = location.state as { from?: string; email?: string } | null;
  const { branding, error: brandingError } = useBrandingState();
  // On a custom domain whose root opens an app, that app is home.
  const rootLanding = branding?.landings?.find(
    (landing) => landing.path === "/",
  );
  const redirectTo = signInDestination(
    loginState?.from ||
      safeReturnPath(new URLSearchParams(location.search).get("next")),
    landingTarget(rootLanding),
  );
  const agentSignupLink = useAgentSignupLink(redirectTo);
  const [email, setEmail] = useState(loginState?.email || "");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(() => {
    const text = signinErrorText(
      new URLSearchParams(location.search).get("signin_error"),
    );
    return text ? i18nT(text) : null;
  });
  const organizationDeleted =
    new URLSearchParams(location.search).get("notice") ===
    ORGANIZATION_DELETED_NOTICE;
  const [submitting, setSubmitting] = useState(false);
  const [needsSetup, setNeedsSetup] = useState(false);
  const [oidcConfig, setOidcConfig] = useState<OIDCConfig | null>(null);
  const [oidcConfigError, setOidcConfigError] = useState<string | null>(null);
  // MFA challenge state. When the password step returns
  // mfa_required, we render the 6-digit code prompt instead of the
  // email/password form. The challenge token expires in 5 min.
  const [mfaChallenge, setMfaChallenge] = useState<{
    token: string;
    email: string;
  } | null>(null);
  const [mfaCode, setMfaCode] = useState("");

  useEffect(() => {
    let active = true;
    fetch("/api/auth/setup/status", { cache: "no-store" })
      .then((res) =>
        res.ok ? (res.json() as Promise<{ needs_setup?: boolean }>) : null,
      )
      .then((data) => {
        if (active && data?.needs_setup === true) {
          setNeedsSetup(true);
        }
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    fetchOidcConfig()
      .then((config) => {
        setOidcConfig(config);
        setOidcConfigError(null);
      })
      .catch((err) => {
        setOidcConfig(null);
        setOidcConfigError(
          err instanceof Error
            ? err.message
            : defineSourceText("OIDC config request failed"),
        );
      });
  }, []);

  useEffect(() => {
    if (branding?.display_name) {
      document.title = branding.display_name;
    }
  }, [branding?.display_name]);

  if (loading) {
    return <FullScreenLoader />;
  }

  if (needsSetup) {
    return <Navigate to="/setup" replace />;
  }

  if (user) {
    const target = user.force_password_change ? "/change-password" : redirectTo;
    return needsFullPageLoad(target) ? (
      <FullPageRedirect to={target} />
    ) : (
      <Navigate to={target} replace />
    );
  }

  /** After sign-in: a route of this app, or a hosted app page loaded afresh. */
  function continueTo(forcePasswordChange: boolean) {
    const target = forcePasswordChange ? "/change-password" : redirectTo;
    if (needsFullPageLoad(target)) {
      window.location.replace(target);
      return;
    }
    navigate(target, { replace: true, state: { from: redirectTo } });
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const result = await login(email, password);
      if (result.mfa) {
        setMfaChallenge({
          token: result.mfa.challenge_token,
          email: result.mfa.email,
        });
        setMfaCode("");
        return;
      }
      continueTo(Boolean(result.user?.force_password_change));
      return;
    } catch (err) {
      if (err instanceof ApiRequestError) {
        setError(err.message);
      } else {
        setError(t(coreMessages.unexpectedError));
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function handleMfaSubmit(e: FormEvent) {
    e.preventDefault();
    if (!mfaChallenge) return;
    setError(null);
    setSubmitting(true);
    try {
      const authedUser = await verifyMfa(mfaChallenge.token, mfaCode);
      continueTo(Boolean(authedUser.force_password_change));
    } catch (err) {
      if (err instanceof ApiRequestError) {
        setError(err.message);
      } else {
        setError(t(coreMessages.authMfaInvalidCode));
      }
    } finally {
      setSubmitting(false);
    }
  }

  function handleCancelMfa() {
    setMfaChallenge(null);
    setMfaCode("");
    setPassword("");
    setError(null);
  }

  function handleSSOLogin() {
    window.location.href = `/api/auth/oidc/authorize?${new URLSearchParams({ next: redirectTo })}`;
  }

  function handleMicrosoftLogin() {
    window.location.href = `/api/auth/microsoft/authorize?${new URLSearchParams({ next: redirectTo })}`;
  }

  function handleGoogleLogin() {
    window.location.href = `/api/auth/google/authorize?${new URLSearchParams({ next: redirectTo })}`;
  }

  const showLocalAuth = oidcConfig !== null && !oidcConfig.oidc_enabled;
  const showSSO = oidcConfig?.oidc_enabled;
  const showMicrosoft = oidcConfig?.microsoft_enabled === true;
  const showGoogle = oidcConfig?.google_enabled === true;
  const showProviders = showSSO || showMicrosoft || showGoogle;

  return (
    <div className="flex h-screen flex-col items-center justify-center bg-background">
      <Card className="w-full max-w-sm">
        <CardHeader className="items-center text-center">
          {branding?.logo_url ? (
            <LogoWithFallback
              src={branding.logo_url}
              alt={branding.display_name ?? i18nT("Logo")}
            />
          ) : (
            <Brand variant="stacked" className="mx-auto mb-2 h-28 w-auto" />
          )}
          <CardTitle className="sr-only">
            {branding?.display_name ?? i18nT("Lodge")}
          </CardTitle>
          <CardDescription>
            {branding?.display_name
              ? t(coreMessages.authSignInToBrand, {
                  brand: branding.display_name,
                })
              : t(coreMessages.authSignInContinue)}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {brandingError && (
            <p className="rounded border border-amber-300/70 bg-amber-50 px-3 py-2 text-xs text-amber-900">
              {i18nT(
                "Branding could not be loaded. Lodge is showing the neutral sign-in screen until the branding endpoint recovers.",
              )}
            </p>
          )}
          {mfaChallenge ? (
            <form onSubmit={handleMfaSubmit} className="flex flex-col gap-3">
              <p className="text-sm text-muted-foreground">
                {t(coreMessages.authMfaPrompt, {
                  email: mfaChallenge.email,
                })}
              </p>
              <Input
                type="text"
                inputMode="numeric"
                placeholder="123456"
                value={mfaCode}
                onChange={(e) => setMfaCode(e.target.value)}
                required
                autoFocus
                autoComplete="one-time-code"
              />
              {error && <p className="text-sm text-destructive">{error}</p>}
              <Button type="submit" disabled={submitting} className="w-full">
                {submitting
                  ? t(coreMessages.authMfaVerifying)
                  : t(coreMessages.authMfaVerify)}
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={handleCancelMfa}
              >
                {t(coreMessages.cancel)}
              </Button>
            </form>
          ) : (
            <>
              {organizationDeleted && (
                <p
                  role="status"
                  className="rounded border border-border bg-muted/40 px-3 py-2 text-sm"
                >
                  {i18nT(
                    "Your organization and its data were deleted, and its subscription was canceled.",
                  )}
                </p>
              )}
              {oidcConfigError && (
                <p className="rounded border border-destructive/50 bg-destructive/10 px-3 py-2 text-sm text-destructive">
                  {i18nT(
                    "Sign-in configuration could not be loaded. Refresh and try again; local sign-in is hidden until authentication settings are confirmed.",
                  )}
                </p>
              )}
              {!oidcConfigError && oidcConfig === null && (
                <p className="text-center text-sm text-muted-foreground">
                  {i18nT("Loading sign-in configuration...")}
                </p>
              )}
              {showSSO && (
                <Button
                  variant="default"
                  className="w-full"
                  onClick={handleSSOLogin}
                >
                  {oidcConfig?.provider_name
                    ? t(coreMessages.authSignInWith, {
                        provider: oidcConfig.provider_name,
                      })
                    : t(coreMessages.authSignInWithSso)}
                </Button>
              )}

              {showGoogle && <GoogleSignInButton onClick={handleGoogleLogin} />}

              {showMicrosoft && (
                <MicrosoftSignInButton onClick={handleMicrosoftLogin} />
              )}

              {error && !showLocalAuth && (
                <p className="text-sm text-destructive">{error}</p>
              )}

              {showProviders && showLocalAuth && (
                <div className="flex items-center gap-3">
                  <Separator className="flex-1" />
                  <span className="text-xs text-muted-foreground">
                    {t(coreMessages.authOr)}
                  </span>
                  <Separator className="flex-1" />
                </div>
              )}

              {showLocalAuth && (
                <form onSubmit={handleSubmit} className="flex flex-col gap-3">
                  <Input
                    type="email"
                    placeholder={t(coreMessages.authEmail)}
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    required
                    autoFocus
                  />
                  <Input
                    type="password"
                    placeholder={t(coreMessages.authPassword)}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    required
                  />
                  <Link
                    to="/set-password?reset=1"
                    state={{ email }}
                    className="self-end text-sm underline underline-offset-4"
                  >
                    {i18nT("Forgot password?")}
                  </Link>
                  {error && <p className="text-sm text-destructive">{error}</p>}
                  <Button
                    type="submit"
                    disabled={submitting}
                    className="w-full"
                  >
                    {submitting
                      ? t(coreMessages.authSigningIn)
                      : t(coreMessages.authSignIn)}
                  </Button>
                </form>
              )}
            </>
          )}
          {agentSignupLink && !mfaChallenge && (
            <div className="space-y-1 text-center text-sm text-muted-foreground">
              <p>
                {i18nT("New to Lodge?")}{" "}
                <a
                  href={agentSignupLink}
                  className="font-medium text-foreground underline underline-offset-4"
                >
                  {i18nT("Create a free account")}
                </a>
              </p>
              <p className="text-xs">
                {i18nT(
                  "When your account is ready, connect again from your AI app.",
                )}
              </p>
            </div>
          )}
        </CardContent>
      </Card>
      <p className="mt-6 text-center text-xs text-muted-foreground">
        <Link to="/status" className="hover:text-foreground">
          {t(coreMessages.authSystemStatus)}
        </Link>
      </p>
      <LocaleSelect
        className="mt-3 rounded border border-border bg-background px-2 py-1 text-xs"
        value={locale}
        onChange={setAnonymousLocale}
      />
    </div>
  );
}
