import { lazy, Suspense } from "react";
import { Outlet, useLocation } from "react-router-dom";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { DeferredBroadcastBanner } from "./DeferredBroadcastBanner";
import { Sidebar } from "./Sidebar";
import { ShellSplitLayout } from "./ShellSplitLayout";
import { TopBar } from "./TopBar";
import { useI18n } from "@/lib/i18n";
import { ProductTourMount } from "@/modules/onboarding/ProductTourMount";
import { OutsideBuildMount } from "@/modules/welcome/OutsideBuildMount";

const LazyConversationRouteProvider = lazy(
  () => import("./ConversationRouteProvider"),
);

interface FullWorkspaceShellProps {
  activeProjectId: string | null;
  initialConversationLoad: "eager" | "manual";
  broadcastInitialDelayMs: number;
}

export function FullWorkspaceShell({
  activeProjectId,
  initialConversationLoad,
  broadcastInitialDelayMs,
}: FullWorkspaceShellProps) {
  const { t: i18nT } = useI18n();
  const { pathname } = useLocation();
  const needsConversationRouteProvider =
    pathname === "/research" || pathname.endsWith("/research");
  const outlet = (
    <ErrorBoundary>
      <Outlet />
    </ErrorBoundary>
  );

  return (
    <div className="h-screen w-screen overflow-hidden">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-background focus:px-3 focus:py-2 focus:text-sm focus:shadow-md focus:ring-2 focus:ring-ring"
      >
        {i18nT("Skip to main content")}
      </a>
      <ShellSplitLayout
        id="workspace-layout-h"
        defaultPercent={12}
        collapsedPercent={3.5}
        maxPercent={22}
        sidebar={(collapsed, toggle) => (
          <Sidebar collapsed={collapsed} onToggle={toggle} />
        )}
      >
        <div className="flex h-full flex-col overflow-hidden">
          <DeferredBroadcastBanner
            projectId={activeProjectId}
            initialDelayMs={broadcastInitialDelayMs}
          />
          <TopBar />
          <main
            id="main-content"
            className={`min-h-0 flex-1 overflow-y-auto ${needsConversationRouteProvider ? "p-0" : "p-2"}`}
          >
            {needsConversationRouteProvider ? (
              <Suspense fallback={<div className="h-full bg-background" />}>
                <LazyConversationRouteProvider
                  initialLoad={initialConversationLoad}
                >
                  {outlet}
                </LazyConversationRouteProvider>
              </Suspense>
            ) : (
              outlet
            )}
          </main>
        </div>
      </ShellSplitLayout>
      <OutsideBuildMount projectId={activeProjectId} />
      <ProductTourMount projectId={activeProjectId} />
    </div>
  );
}
