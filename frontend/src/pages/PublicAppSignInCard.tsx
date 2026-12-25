/**
 * The branded card a hosted app's sign-in page is built from: the app's logo
 * and name, a short line saying what to do, then the ways to sign in, and
 * last the app's quiet "build your own" line unless the publisher hid it.
 *
 * The logo is the publisher's, cleaned by the server into an inline image that
 * loads nothing. A single-color logo takes the page's text color so it reads in
 * light and dark; a colored one keeps its colors.
 */

import { useMemo, type ReactNode } from "react";
import { Card, CardDescription } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { useI18n } from "@/lib/i18n";
import { logoFollowsText } from "@/modules/app-workspace/appLogo";
import type { PublicAppAccess } from "@/modules/app-workspace/publicAppSignIn";
import { BuildYourOwnLine } from "./PublicAppBadge";

/** Google's "G" mark, bundled with Lodge rather than loaded from Google. */
const GOOGLE_G_MARK = "/connector-logos/google-workspace.svg";

/** Every way to sign in on the card is one full-width 40px button. */
export const SIGN_IN_BUTTON_CLASS = "h-10 w-full";

export function SignInCard({
  access,
  line,
  lineTone = "status",
  children,
}: {
  access: Pick<PublicAppAccess, "app_name" | "logo">;
  /** What the person should do, or what just went wrong. */
  line: string;
  lineTone?: "status" | "alert";
  children: ReactNode;
}) {
  return (
    <div className="flex h-full w-full justify-center overflow-y-auto px-4 py-8 sm:items-center">
      <Card className="h-fit w-full max-w-sm px-6 sm:p-8" role="region" aria-label={access.app_name}>
        <header className="flex flex-col items-center gap-3 text-center">
          {access.logo ? <AppLogo logo={access.logo} /> : null}
          {access.app_name ? (
            <h1 className="text-lg font-semibold leading-tight text-foreground">
              {access.app_name}
            </h1>
          ) : null}
          <CardDescription
            className={lineTone === "alert" ? "text-destructive" : undefined}
            role={lineTone}
          >
            {line}
          </CardDescription>
        </header>
        {children}
        <BuildYourOwnLine />
      </Card>
    </div>
  );
}

/** The logo is decorative: the app's name follows it. */
function AppLogo({ logo }: { logo: string }) {
  // Decoding the logo is not free: do it once per logo, not on every keystroke.
  const mask = useMemo(
    () => (logoFollowsText(logo) ? `url("${logo}") center / contain no-repeat` : null),
    [logo],
  );
  if (mask) {
    return (
      <span
        aria-hidden="true"
        data-testid="app-logo"
        className="block h-12 w-full max-w-[220px] bg-foreground"
        style={{ mask, WebkitMask: mask }}
      />
    );
  }
  return (
    <img
      src={logo}
      alt=""
      aria-hidden="true"
      data-testid="app-logo"
      className="block h-12 w-auto max-w-[220px] object-contain"
      draggable={false}
    />
  );
}

/**
 * "Sign in with Google" as Google's branding guidelines draw it: the full-color
 * "G" on white with a gray outline in light mode, on near-black in dark mode,
 * 40px tall with 12px padding and a 10px gap, in the pill shape the guidelines
 * allow so it matches the card's other buttons.
 */
export function GoogleSignInButton({
  onClick,
  busy,
}: {
  onClick: () => void;
  busy: boolean;
}) {
  const { t: i18nT } = useI18n();
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={busy}
      className="flex h-10 w-full items-center justify-center gap-2.5 rounded-full border border-[#747775] bg-white px-3 text-sm font-medium text-[#1F1F1F] transition-colors hover:bg-[#F2F2F2] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60 dark:border-[#8E918F] dark:bg-[#131314] dark:text-[#E3E3E3] dark:hover:bg-[#1F1F20]"
      style={{ fontFamily: "Roboto, Arial, sans-serif" }}
    >
      <img src={GOOGLE_G_MARK} alt="" aria-hidden="true" className="h-5 w-5" draggable={false} />
      <span>{busy ? i18nT("Opening Google") : i18nT("Sign in with Google")}</span>
    </button>
  );
}

/** A thin rule with a word in the middle, between ways to sign in. */
export function SignInDivider({ label }: { label: string }) {
  return (
    <div className="flex items-center gap-3 text-xs text-muted-foreground" role="separator">
      <Separator className="flex-1" />
      <span>{label}</span>
      <Separator className="flex-1" />
    </div>
  );
}
