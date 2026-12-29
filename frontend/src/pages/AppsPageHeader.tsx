/** The Apps page's one header row: whose apps these are, search, and the person's menu. */

import type { ReactNode } from "react";
import { IconApps, IconArrowUpRight, IconLogout } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useI18n } from "@/lib/i18n";
import type { AppsPageSection } from "@/modules/apps-page/appsPageData";

export function AppsPageHeader({
  brandLogo,
  organization,
  person,
  platform,
  onSignOut,
  children,
}: {
  brandLogo: string | null;
  organization: string | null;
  person: AppsPageSection["person"] | null;
  /** The person also works in Lodge, so the page offers a way there. */
  platform: boolean;
  onSignOut: () => void;
  /** The search field, once there are apps to search. */
  children?: ReactNode;
}) {
  const { t: i18nT } = useI18n();
  return (
    <header className="flex h-14 shrink-0 items-center gap-3 border-b border-border px-4 sm:px-6">
      <div className="flex min-w-0 shrink-0 items-center gap-2.5 md:flex-1">
        {brandLogo ? (
          <img src={brandLogo} alt="" aria-hidden="true" className="h-7 w-auto max-w-[120px] object-contain" />
        ) : (
          <IconApps className="size-5 shrink-0 text-muted-foreground" aria-hidden="true" />
        )}
        <h1 className="text-body font-semibold">{i18nT("Apps")}</h1>
        {organization ? (
          <span className="hidden min-w-0 truncate text-body text-muted-foreground md:inline" title={organization}>
            {organization}
          </span>
        ) : null}
      </div>
      <div className="min-w-0 flex-1 md:max-w-md">{children}</div>
      <div className="flex shrink-0 items-center justify-end gap-2 md:flex-1">
        {platform ? (
          <Button asChild size="sm" variant="ghost" className="hidden sm:inline-flex">
            <a href="/">
              {i18nT("Open Lodge")}
              <IconArrowUpRight aria-hidden="true" />
            </a>
          </Button>
        ) : null}
        {person ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                aria-label={i18nT("User menu")}
                className="flex size-8 shrink-0 items-center justify-center rounded-full bg-muted text-label font-semibold text-foreground transition-colors hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {Array.from(person.name.trim())[0]?.toUpperCase() ?? "?"}
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="min-w-52 max-w-80">
              <div className="px-2.5 py-1.5">
                <p className="break-words text-sm font-medium">{person.name}</p>
                {person.email && person.email !== person.name ? (
                  <p className="break-all text-xs text-muted-foreground">{person.email}</p>
                ) : null}
              </div>
              <DropdownMenuSeparator />
              {platform ? (
                <DropdownMenuItem asChild className="sm:hidden">
                  <a href="/">
                    <IconArrowUpRight aria-hidden="true" />
                    {i18nT("Open Lodge")}
                  </a>
                </DropdownMenuItem>
              ) : null}
              <DropdownMenuItem onSelect={onSignOut}>
                <IconLogout aria-hidden="true" />
                {i18nT("Sign out")}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
      </div>
    </header>
  );
}
