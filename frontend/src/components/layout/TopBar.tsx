import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import { ProjectSwitcher } from "@/components/layout/ProjectSwitcher";
import { scheduleWhenIdle } from "@/components/layout/scheduleWhenIdle";
import {
  ShellAppsIcon,
  ShellBellIcon,
  ShellSearchIcon,
} from "@/components/layout/ShellIcons";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { TopBarUserMenu } from "@/components/layout/TopBarUserMenu";
import { coreMessages, defineText, useI18n } from "@/lib/i18n";
import type { MessageDescriptor } from "@/lib/i18n";
import { useCommandPalette } from "@/modules/search/CommandPaletteContext";
import { ProjectBranchControl } from "@/modules/branches/ProjectBranchControl";
import { useAuth } from "@/providers/AuthProvider";

const PreferencesDialog = lazy(() =>
  import("@/components/PreferencesDialog").then((module) => ({
    default: module.PreferencesDialog,
  })),
);
const APPS_LABEL = defineText("Apps");

const NotificationBell = lazy(() =>
  import("@/modules/notifications/NotificationBell").then((module) => ({
    default: module.NotificationBell,
  })),
);

interface TopBarProps {
  admin?: boolean;
}

/** Path → message-descriptor for the admin breadcrumb. The longest
 * matching prefix wins. Replaces the previous ``Record<string, string>``
 * which hardcoded English. ``deriveBreadcrumb`` resolves each
 * descriptor against the current locale at render time. */
const ADMIN_BREADCRUMBS: Record<string, MessageDescriptor> = {
  "/admin": coreMessages.adminDashboard,
  "/admin/projects": coreMessages.adminProjects,
  "/admin/users": coreMessages.adminUsers,
  "/admin/guests": coreMessages.adminGuests,
  "/admin/config": coreMessages.adminConfig,
};

// navigator.platform is deprecated + returns "" in hardened modes;
// prefer userAgentData.platform (WICG standard) and fall back to
// the UA string — NOT platform — for Safari and similar.
// Computed once at module load — the platform doesn't change between renders.
const IS_MAC: boolean = (() => {
  if (typeof navigator === "undefined") return false;
  const uaData = (
    navigator as Navigator & { userAgentData?: { platform?: string } }
  ).userAgentData;
  if (uaData?.platform) return uaData.platform === "macOS";
  return /Mac|iPhone|iPad/i.test(navigator.userAgent);
})();

/** The breadcrumb label, or null when it would add nothing.
 *
 * Admin and artifacts pages sit outside a project, so naming where you are is
 * the only orientation the header gives. Inside a project the switcher already
 * names it, and a fixed "Home /" in front of it is chrome. */
function deriveBreadcrumb(
  pathname: string,
  admin: boolean,
  t: (descriptor: MessageDescriptor) => string,
): string | null {
  if (admin) {
    // Match the longest prefix.
    let best: MessageDescriptor = coreMessages.adminBreadcrumb;
    let bestLen = 0;
    for (const path of Object.keys(ADMIN_BREADCRUMBS)) {
      if (pathname === path || pathname.startsWith(path + "/")) {
        if (path.length > bestLen) {
          best = ADMIN_BREADCRUMBS[path];
          bestLen = path.length;
        }
      }
    }
    return t(best);
  }
  if (pathname.startsWith("/artifacts")) return t(coreMessages.navArtifacts);
  return null;
}

export function TopBar({ admin = false }: TopBarProps) {
  const location = useLocation();
  const { user } = useAuth();
  const { open: openPalette } = useCommandPalette();
  const { t } = useI18n();
  const [preferencesOpen, setPreferencesOpen] = useState(false);
  const breadcrumb = deriveBreadcrumb(location.pathname, admin, t);

  return (
    <>
      <header className="flex h-10 shrink-0 items-center justify-between border-b border-border bg-background px-2">
        {/* Breadcrumb + project */}
        <div className="flex min-w-0 items-center gap-2 text-sm">
          {breadcrumb ? (
            <>
              <span className="font-medium text-foreground">{breadcrumb}</span>
              <span className="text-muted-foreground/50">/</span>
            </>
          ) : null}
          <ProjectSwitcher readOnly={!admin} />
        </div>

        {/* Right-hand cluster: environment + search + notification + user */}
        <div className="flex items-center gap-1">
          {!admin ? <ProjectBranchControl /> : null}
          {user && (
            <ShellTooltip label={t(APPS_LABEL)}>
              {/* The Apps page is its own page, outside this shell. */}
              <a
                href="/apps"
                aria-label={t(APPS_LABEL)}
                className="inline-flex size-7 items-center justify-center rounded-sm text-muted-foreground hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <ShellAppsIcon className="h-4 w-4" />
              </a>
            </ShellTooltip>
          )}
          {user && (
            <ShellTooltip
              label={`${t(coreMessages.openSearch)} (${IS_MAC ? "⌘K" : "Ctrl K"})`}
            >
              <button
                type="button"
                aria-label={t(coreMessages.openSearch)}
                onClick={openPalette}
                className="inline-flex size-7 items-center justify-center rounded-sm text-muted-foreground hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <ShellSearchIcon className="h-4 w-4" />
                <span className="sr-only">{t(coreMessages.search)}</span>
              </button>
            </ShellTooltip>
          )}
          {user && <DeferredNotificationBell key={user.user_id} />}
          {user && (
            <TopBarUserMenu
              admin={admin}
              onPreferences={() => setPreferencesOpen(true)}
            />
          )}
        </div>
      </header>
      {preferencesOpen ? (
        <Suspense fallback={null}>
          <PreferencesDialog
            open={preferencesOpen}
            onOpenChange={setPreferencesOpen}
          />
        </Suspense>
      ) : null}
    </>
  );
}

function DeferredNotificationBell() {
  const [show, setShow] = useState(false);
  const [openOnLoad, setOpenOnLoad] = useState(false);
  const loadBell = useCallback(() => {
    setShow(true);
  }, []);
  // Load the bell once the page is idle so its unread badge appears without
  // the person hovering it first: decision cards rely on that badge.
  useEffect(() => scheduleWhenIdle(loadBell), [loadBell]);

  return show ? (
    <Suspense fallback={<NotificationBellPlaceholder />}>
      <NotificationBell initialOpen={openOnLoad} />
    </Suspense>
  ) : (
    <NotificationBellPlaceholder
      onLoad={loadBell}
      onOpen={() => {
        setOpenOnLoad(true);
        loadBell();
      }}
    />
  );
}

function NotificationBellPlaceholder({
  onLoad,
  onOpen,
}: {
  onLoad?: () => void;
  onOpen?: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="relative">
      <button
        type="button"
        aria-label={i18nT("Notifications")}
        aria-haspopup="true"
        onClick={onOpen}
        onFocus={onLoad}
        onMouseEnter={onLoad}
        className="relative inline-flex size-7 items-center justify-center rounded-sm text-muted-foreground hover:bg-surface-hover hover:text-foreground"
      >
        <ShellBellIcon size={18} />
      </button>
    </div>
  );
}
