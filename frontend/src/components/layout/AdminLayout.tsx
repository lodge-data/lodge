import { Navigate, Outlet, useLocation } from "react-router-dom";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import { adminPathAllowed } from "@/modules/admin/adminNav";
import { DeferredBroadcastBanner } from "./DeferredBroadcastBanner";
import { AdminSidebar } from "./AdminSidebar";
import { ShellSplitLayout } from "./ShellSplitLayout";
import { TopBar } from "./TopBar";
import { useI18n } from "@/lib/i18n";

const BROADCAST_INITIAL_DELAY_MS = 4_000;

/** Route-level guard behind the nav: a deep link to an admin page the
 * caller may not use (wrong authority, or a plan without the entitlement)
 * lands on the dashboard instead of a wall of 403s. RequireAdmin has already
 * resolved the caller's access before this renders. */
export function AdminLayout() {
  const { t: i18nT } = useI18n();
  const location = useLocation();
  const { access } = useAdminAccess();
  const blocked = !adminPathAllowed(location.pathname, access);
  return (
    <div className="relative h-screen w-screen overflow-hidden">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-background focus:px-3 focus:py-2 focus:text-sm focus:shadow-md focus:ring-2 focus:ring-ring"
      >
        {i18nT("Skip to main content")}
      </a>
      <ShellSplitLayout
        id="admin-layout-h"
        defaultPercent={14}
        collapsedPercent={4}
        maxPercent={25}
        sidebar={(collapsed, toggle) => (
          <AdminSidebar collapsed={collapsed} onToggle={toggle} />
        )}
      >
        <div className="flex h-full flex-col overflow-hidden">
          <DeferredBroadcastBanner
            initialDelayMs={BROADCAST_INITIAL_DELAY_MS}
          />
          <TopBar admin />
          <main
            id="main-content"
            className="relative flex-1 overflow-y-auto p-4"
          >
            <ErrorBoundary>
              {blocked ? <Navigate to="/admin" replace /> : <Outlet />}
            </ErrorBoundary>
          </main>
        </div>
      </ShellSplitLayout>
    </div>
  );
}
