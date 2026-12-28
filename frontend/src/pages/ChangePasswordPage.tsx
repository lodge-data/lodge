import { type FormEvent, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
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
import { useAuth } from "@/providers/AuthProvider";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function ChangePasswordPage() {
  const { t: i18nT } = useI18n();
  const { logout, refresh, user } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const redirectTo = (location.state as { from?: string } | null)?.from || "/";
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (newPassword !== confirmPassword) {
      setError(defineSourceText("Passwords do not match."));
      return;
    }
    setSubmitting(true);
    try {
      await apiFetch("/auth/change-password", {
        method: "POST",
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
        }),
      });
      await refresh();
      navigate(redirectTo === "/change-password" ? "/" : redirectTo, {
        replace: true,
      });
    } catch (err) {
      setError(
        err instanceof ApiRequestError
          ? err.message
          : defineSourceText("Could not change password."),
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
          <CardTitle>{i18nT("Change Password")}</CardTitle>
          <CardDescription>
            {user?.email ?? i18nT("Update your Lodge password.")}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit} className="flex flex-col gap-3">
            <Input
              type="password"
              placeholder={i18nT("Current password")}
              value={currentPassword}
              onChange={(event) => setCurrentPassword(event.target.value)}
              required
              autoFocus
              autoComplete="current-password"
            />
            <Input
              type="password"
              placeholder={i18nT("New password")}
              value={newPassword}
              onChange={(event) => setNewPassword(event.target.value)}
              required
              minLength={12}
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
            <Button type="submit" disabled={submitting} className="w-full">
              {submitting ? i18nT("Saving...") : i18nT("Change password")}
            </Button>
            <Button type="button" variant="ghost" onClick={logout}>
              {i18nT("Sign out")}
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
