/**
 * The "Built with Lodge" badge in a public app's corner, and the one quiet
 * "build your own" line under its sign-in card. Both link to Lodge signup with
 * the app's referral code, and both disappear when the app's managers hide
 * the badge (the server then sends no badge).
 */

import { createContext, useContext, useEffect, useMemo, type ReactNode } from "react";
import { Brand } from "@/components/Brand";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import {
  badgeHref,
  reportBadgeEvent,
  reportBadgeViewOnce,
  sessionStorageOrNull,
  type BadgeSurface,
  type PublicAppBadge,
} from "@/modules/app-workspace/publicAppBadge";

interface BadgeContextValue {
  link: string;
  badge: PublicAppBadge;
}

const BadgeContext = createContext<BadgeContextValue | null>(null);

/** Makes the app's badge available to the corner and the sign-in card. */
export function PublicAppBadgeProvider({
  link,
  badge,
  children,
}: {
  link: string | null;
  badge: PublicAppBadge | null;
  children: ReactNode;
}) {
  const value = useMemo(() => (link && badge ? { link, badge } : null), [link, badge]);
  return <BadgeContext.Provider value={value}>{children}</BadgeContext.Provider>;
}

function useBadgeView(surface: BadgeSurface): BadgeContextValue | null {
  const value = useContext(BadgeContext);
  const link = value?.link;
  const badge = value?.badge;
  useEffect(() => {
    if (link && badge) reportBadgeViewOnce(link, badge, surface, sessionStorageOrNull());
  }, [badge, link, surface]);
  return value;
}

/** The link both surfaces render: Lodge signup in a new tab, the click reported. */
function BadgeLink({
  value,
  surface,
  className,
  children,
}: {
  value: BadgeContextValue;
  surface: BadgeSurface;
  className: string;
  children: ReactNode;
}) {
  return (
    <a
      href={badgeHref(value.badge)}
      target="_blank"
      rel="noopener noreferrer"
      onClick={() => reportBadgeEvent(value.link, "clicked", surface)}
      className={className}
    >
      {children}
    </a>
  );
}

export function BuiltWithLodgeBadge({ className }: { className: string }) {
  const { t: i18nT } = useI18n();
  const value = useBadgeView("chrome");
  if (!value) return null;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <BadgeLink
          value={value}
          surface="chrome"
          className={cn("inline-flex items-center gap-1.5 px-2.5 py-1 text-[11px] font-medium", className)}
        >
          <Brand variant="icon" alt="" className="h-3.5 w-3.5" />
          {i18nT("Built with Lodge")}
        </BadgeLink>
      </TooltipTrigger>
      <TooltipContent side="top" sideOffset={6}>
        {i18nT("Build your own app like this with Lodge")}
      </TooltipContent>
    </Tooltip>
  );
}

/** One muted line under a sign-in card. It never competes with signing in. */
export function BuildYourOwnLine() {
  const { t: i18nT } = useI18n();
  const value = useBadgeView("sign_in");
  if (!value) return null;
  return (
    <p className="mt-4 text-center text-xs text-muted-foreground">
      <BadgeLink
        value={value}
        surface="sign_in"
        className="underline-offset-4 hover:text-foreground hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
      >
        {i18nT("Build your own app like this with Lodge")}
      </BadgeLink>
    </p>
  );
}
