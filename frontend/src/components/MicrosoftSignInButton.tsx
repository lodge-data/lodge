import { Button } from "@/components/ui/button";
import { coreMessages, useI18n } from "@/lib/i18n";

/**
 * The Microsoft four-square mark. Microsoft's sign-in branding guidelines ask for the logo in its
 * own four colors, so these are fixed brand colors, not theme tokens. Button sizes it like any icon.
 */
function MicrosoftLogo() {
  return (
    <svg viewBox="0 0 21 21" aria-hidden="true">
      <rect x="1" y="1" width="9" height="9" fill="#F25022" />
      <rect x="11" y="1" width="9" height="9" fill="#7FBA00" />
      <rect x="1" y="11" width="9" height="9" fill="#00A4EF" />
      <rect x="11" y="11" width="9" height="9" fill="#FFB900" />
    </svg>
  );
}

/**
 * "Sign in with Microsoft" with Microsoft's logo, the one place that draws it. The login page shows
 * it as the outline alternative to password sign-in; the Marketplace page as its only action.
 */
export function MicrosoftSignInButton({
  onClick,
  variant = "outline",
}: {
  onClick: () => void;
  variant?: "outline" | "default";
}) {
  const { t } = useI18n();
  return (
    <Button variant={variant} className="w-full" onClick={onClick}>
      <MicrosoftLogo />
      {t(coreMessages.authSignInWith, { provider: "Microsoft" })}
    </Button>
  );
}
