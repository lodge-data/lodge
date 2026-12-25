import { IconLoader2 } from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { refreshSession } from "@/api/client";
import { apiErrorCode, extractErrorMessage } from "@/api/response";
import { Brand } from "@/components/Brand";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { type LocalizedText, defineText, useI18n } from "@/lib/i18n";
import {
  ACCOUNT_SETTINGS_PATH,
  confirmEmailChange,
  confirmTokenFromHash,
  type ConfirmFailure,
} from "@/modules/account/emailChangeApi";
import { useAuth } from "@/providers/AuthProvider";

type Outcome =
  | { kind: "confirming" }
  | { kind: "confirmed"; email: string }
  | { kind: "failed"; code: ConfirmFailure | "error"; message: string };

const FAILURES: Record<
  ConfirmFailure | "error",
  { title: LocalizedText; body: LocalizedText; retry: boolean }
> = {
  error: {
    title: defineText("The email could not be confirmed"),
    body: defineText("Something went wrong. Open the link again."),
    retry: true,
  },
  expired: {
    title: defineText("This link has expired"),
    body: defineText(
      "Your login email did not change. Start the change again from your account settings.",
    ),
    retry: true,
  },
  used: {
    title: defineText("This link was already used"),
    body: defineText(
      "Your login email already changed. Sign in with your new email.",
    ),
    retry: false,
  },
  withdrawn: {
    title: defineText("This change was cancelled"),
    body: defineText(
      "It was cancelled or replaced by a newer request, so your login email did not change. Use the newest link you received.",
    ),
    retry: true,
  },
  taken: {
    title: defineText("This address is already in use"),
    body: defineText(
      "Another Lodge account already uses this address, so your login email did not change. Choose a different address.",
    ),
    retry: true,
  },
  invalid: {
    title: defineText("This link is not valid"),
    body: defineText(
      "Check that you opened the whole link from the email. Your login email did not change.",
    ),
    retry: true,
  },
  not_changeable: {
    title: defineText("This email cannot change here"),
    body: defineText(
      "Your login email did not change. Ask an administrator of your organization for help.",
    ),
    retry: false,
  },
};

function isConfirmFailure(code: string | undefined): code is ConfirmFailure {
  return code !== undefined && code !== "error" && code in FAILURES;
}

/** Where a confirmation link lands: confirms once, then says plainly what happened. */
export function ConfirmEmailChangePage() {
  const { t: i18nT } = useI18n();
  const location = useLocation();
  const { user, logout } = useAuth();
  const [outcome, setOutcome] = useState<Outcome>({ kind: "confirming" });
  const started = useRef(false);
  const token = confirmTokenFromHash(location.hash);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    if (!token) {
      setOutcome({ kind: "failed", code: "invalid", message: "" });
      return;
    }
    confirmEmailChange(token)
      .then(async ({ email }) => {
        window.history.replaceState(null, "", location.pathname);
        // Every session of the changed account was revoked. A refused refresh
        // proves this browser held one of them; a browser signed in to a
        // different account keeps its session.
        if (user && (await refreshSession()) === "refused") await logout();
        setOutcome({ kind: "confirmed", email });
      })
      .catch((error: unknown) => {
        const code = apiErrorCode(error);
        setOutcome({
          kind: "failed",
          code: isConfirmFailure(code) ? code : "error",
          message: extractErrorMessage(error, ""),
        });
      });
  }, [location.pathname, logout, token, user]);

  return (
    <div className="flex h-screen flex-col items-center justify-center bg-background p-4">
      <Card className="w-full max-w-sm">
        <CardHeader className="items-center text-center">
          <Brand variant="stacked" className="mx-auto mb-2 h-28 w-auto" />
          {outcome.kind === "confirming" && (
            <>
              <CardTitle>{i18nT("Confirming your new email")}</CardTitle>
              <CardDescription className="flex items-center justify-center gap-2">
                <IconLoader2 className="h-4 w-4 animate-spin" />
                {i18nT("One moment...")}
              </CardDescription>
            </>
          )}
          {outcome.kind === "confirmed" && (
            <>
              <CardTitle>{i18nT("Your login email changed")}</CardTitle>
              <CardDescription data-testid="confirm-email-result">
                {i18nT(
                  "Sign in with {value0} from now on. Every device was signed out.",
                  { value0: outcome.email },
                )}
              </CardDescription>
            </>
          )}
          {outcome.kind === "failed" && (
            <>
              <CardTitle>{i18nT(FAILURES[outcome.code].title)}</CardTitle>
              <CardDescription data-testid="confirm-email-result">
                {(outcome.code === "error" && outcome.message) ||
                  i18nT(FAILURES[outcome.code].body)}
              </CardDescription>
            </>
          )}
        </CardHeader>
        {outcome.kind !== "confirming" && (
          <CardContent className="flex flex-col gap-2">
            {outcome.kind === "confirmed" ? (
              <Button asChild>
                <Link to="/login" state={{ email: outcome.email }}>
                  {i18nT("Sign in")}
                </Link>
              </Button>
            ) : (
              <>
                {FAILURES[outcome.code].retry && (
                  <Button asChild variant="outline">
                    <Link to={ACCOUNT_SETTINGS_PATH}>
                      {i18nT("Open account settings")}
                    </Link>
                  </Button>
                )}
                <Button asChild variant="ghost">
                  <Link to="/login">{i18nT("Sign in")}</Link>
                </Button>
              </>
            )}
          </CardContent>
        )}
      </Card>
    </div>
  );
}
