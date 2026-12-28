import { type FormEvent, useState } from "react";
import {
  Link,
  useLocation,
  useNavigate,
  useSearchParams,
} from "react-router-dom";
import { ApiRequestError, apiFetch } from "@/api/client";
import { Brand } from "@/components/Brand";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { safeReturnPath } from "@/lib/returnPath";
import { useAuth } from "@/providers/AuthProvider";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface PasswordSetupResponse {
  email: string;
}

export function SetPasswordPage() {
  const navigate = useNavigate();
  const { login } = useAuth();
  const { t: i18nT } = useI18n();
  const [params] = useSearchParams();
  const location = useLocation();
  const token =
    new URLSearchParams(location.hash.slice(1)).get("token") ??
    params.get("token") ??
    "";
  const reset = token.startsWith("reset.");
  const requestReset = !token && params.has("reset");
  const [email, setEmail] = useState<string>(location.state?.email ?? "");
  const [sent, setSent] = useState(false);
  const next = safeReturnPath(params.get("next")) ?? "/";
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [completedEmail, setCompletedEmail] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (requestReset) {
      setSubmitting(true);
      try {
        await apiFetch("/auth/password-reset", {
          method: "POST",
          body: JSON.stringify({ email }),
        });
        setSent(true);
      } catch (err) {
        setError(
          err instanceof ApiRequestError
            ? err.message
            : i18nT("Could not request a reset link."),
        );
      } finally {
        setSubmitting(false);
      }
      return;
    }
    if (!token) {
      setError(defineSourceText("Password setup link is missing its token."));
      return;
    }
    if (password !== confirmPassword) {
      setError(defineSourceText("Passwords do not match."));
      return;
    }
    setSubmitting(true);
    let passwordWasSet = false;
    try {
      const response = await apiFetch<PasswordSetupResponse>(
        "/auth/password-setup",
        {
          method: "POST",
          body: JSON.stringify({ token, password }),
        },
      );
      passwordWasSet = true;
      setCompletedEmail(response.email);
      if (reset) {
        setPassword("");
        setConfirmPassword("");
        return;
      }
      const result = await login(response.email, password);
      if (result.mfa) {
        throw new Error(
          defineSourceText("Unexpected MFA challenge for a new workspace."),
        );
      }
      setPassword("");
      setConfirmPassword("");
      navigate(next, { replace: true });
    } catch (err) {
      setError(
        passwordWasSet
          ? defineSourceText(
              "Password saved, but automatic sign-in failed. Sign in to continue.",
            )
          : err instanceof ApiRequestError
            ? err.message
            : defineSourceText("Could not set password."),
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex h-screen flex-col items-center justify-center bg-background">
      <Card className="w-full max-w-sm">
        <CardHeader className="items-center text-center">
          <Brand variant="stacked" className="mx-auto mb-2 h-28 w-auto" />
          <CardTitle>
            {completedEmail
              ? i18nT("Password Set")
              : requestReset || reset
                ? i18nT("Reset password")
                : i18nT("Set Password")}
          </CardTitle>
          <CardDescription>
            {requestReset
              ? sent
                ? i18nT(
                    "If this account can reset its password, a link will arrive by email.",
                  )
                : i18nT("Enter your email to get a reset link.")
              : (completedEmail ??
                i18nT("Create a password for this Lodge account."))}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {requestReset ? (
            <form onSubmit={handleSubmit} className="flex flex-col gap-3">
              {!sent && (
                <>
                  <Input
                    type="email"
                    aria-label={i18nT("Email")}
                    placeholder={i18nT("Email")}
                    autoComplete="email"
                    autoFocus
                    required
                    value={email}
                    onChange={(event) => setEmail(event.target.value)}
                  />
                  {error && (
                    <p role="alert" className="text-sm text-destructive">
                      {error}
                    </p>
                  )}
                  <Button type="submit" disabled={submitting}>
                    {i18nT("Send reset link")}
                  </Button>
                </>
              )}
              <Link className="text-center text-sm underline" to="/login">
                {i18nT("Back to sign in")}
              </Link>
            </form>
          ) : completedEmail ? (
            <div className="flex flex-col gap-3">
              {error && <p className="text-sm text-destructive">{error}</p>}
              <Button asChild className="w-full">
                <Link to="/login" state={{ from: next, email: completedEmail }}>
                  {i18nT("Sign in to my workspace")}
                </Link>
              </Button>
            </div>
          ) : (
            <form onSubmit={handleSubmit} className="flex flex-col gap-3">
              <Input
                type="password"
                placeholder={i18nT("New password")}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                required
                minLength={12}
                autoFocus
                autoComplete="new-password"
              />
              <Input
                type="password"
                placeholder={i18nT("Confirm password")}
                value={confirmPassword}
                onChange={(event) => setConfirmPassword(event.target.value)}
                required
                minLength={12}
                autoComplete="new-password"
              />
              {error && <p className="text-sm text-destructive">{error}</p>}
              {error && (
                <Link className="text-sm underline" to="/set-password?reset=1">
                  {i18nT("Request a new link")}
                </Link>
              )}
              <Button type="submit" disabled={submitting} className="w-full">
                {submitting ? i18nT("Saving...") : i18nT("Set password")}
              </Button>
            </form>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
