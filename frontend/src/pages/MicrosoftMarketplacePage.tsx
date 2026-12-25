import { useSearchParams } from "react-router-dom";
import { Brand } from "@/components/Brand";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";
import { MICROSOFT_SIGNIN_REFUSALS } from "@/pages/signinRefusals";
import { MicrosoftSignInButton } from "@/components/MicrosoftSignInButton";

/** Fixed text for each refusal the server reports by code, so a crafted link
 * cannot put its own words on this page. */
const LANDING_ERRORS: Record<string, LocalizedText> = {
  ...MICROSOFT_SIGNIN_REFUSALS,
  missing_token: defineText(
    "Open this page from your Microsoft Marketplace purchase to set up your organization.",
  ),
  invalid_token: defineText(
    "Microsoft did not accept this purchase link. Links expire after 24 hours. Open Configure account now again from the Azure portal.",
  ),
  unavailable: defineText(
    "Microsoft could not be reached. Try again in a few minutes.",
  ),
  unsubscribed: defineText("This subscription was canceled."),
  not_purchaser: defineText(
    "Sign in with the Microsoft account that bought or uses this subscription.",
  ),
  already_configured: defineText(
    "Someone else already set up the organization for this subscription. Ask its administrator for an invitation.",
  ),
  account_exists: defineText(
    "A Lodge account already uses this email. Sign in to it, or contact Lodge support to move it to Microsoft billing.",
  ),
  email_unverified: defineText(
    "Microsoft did not confirm this account's email address. Sign in with a work account whose organization has verified its email domain.",
  ),
  unknown_plan: defineText(
    "This plan is not available in Lodge. Contact Lodge support.",
  ),
};
const LANDING_ERROR_FALLBACK = defineText(
  "Setting up your organization did not complete. Try again.",
);

function landingErrorText(code: string | null): LocalizedText | null {
  if (!code) return null;
  return LANDING_ERRORS[code] ?? LANDING_ERROR_FALLBACK;
}

/** Where a Microsoft Marketplace buyer lands after choosing Configure account
 * now. Signing in with Microsoft creates the organization on the plan they
 * bought, with them as its administrator. */
export function MicrosoftMarketplacePage() {
  const { t: i18nT } = useI18n();
  const [params] = useSearchParams();
  const token = params.get("token");
  const error = landingErrorText(params.get("error"));
  const missingToken = !token && !error;

  function handleContinue() {
    if (!token) return;
    window.location.href = `/api/marketplace/microsoft/start?${new URLSearchParams({ token })}`;
  }

  return (
    <div className="flex h-screen flex-col items-center justify-center bg-background">
      <Card className="w-full max-w-sm">
        <CardHeader className="items-center text-center">
          <Brand variant="stacked" className="mx-auto mb-2 h-28 w-auto" />
          <CardTitle>{i18nT("Set up Lodge")}</CardTitle>
          <CardDescription>
            {i18nT(
              "Sign in with Microsoft to create your organization on the plan you bought. You become its administrator and can invite your team from Settings.",
            )}
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {token && (
            <MicrosoftSignInButton variant="default" onClick={handleContinue} />
          )}
          {error && (
            <p role="alert" className="text-sm text-destructive">
              {i18nT(error)}
            </p>
          )}
          {missingToken && (
            <p className="text-sm text-muted-foreground">
              {i18nT(LANDING_ERRORS.missing_token)}
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
