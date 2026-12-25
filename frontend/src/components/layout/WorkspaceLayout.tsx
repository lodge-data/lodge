import { lazy, Suspense, useEffect } from "react";
import { Outlet, useLocation } from "react-router-dom";
import { useActiveProject } from "@/hooks/useActiveProject";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { AppNavigationHistoryProvider } from "@/modules/navigation/AppNavigationHistory";
import { DeferredBroadcastBanner } from "./DeferredBroadcastBanner";
import { TopBar } from "./TopBar";
import { useI18n } from "@/lib/i18n";
import { useAuth } from "@/providers/AuthProvider";
import { LibraryCreateActivity } from "@/modules/library/LibraryCreateActivity";

const BROADCAST_INITIAL_DELAY_MS = 4_000;
const LazyFullWorkspaceShell = lazy(() =>
  import("./FullWorkspaceShell").then((module) => ({
    default: module.FullWorkspaceShell,
  })),
);

/** Match ``/projects/:projectId/...`` and pull the id. Lives outside
 * ``useParams`` because this layout component sits above the per-route
 * routes block and so doesn't have access to the matched params. */
const PROJECT_ID_PATTERN = /^\/projects\/([0-9a-f-]{36})(\/|$)/i;

function isAssetInfoRoute(pathname: string): boolean {
  return (
    /^\/projects\/[^/]+\/(?:documents|files|videos|tables|entities)\/[^/]+\/?$/.test(
      pathname,
    ) ||
    /^\/projects\/[^/]+\/(?:document-workspaces|video-workspaces|publications|spreadsheet|operations-workspaces|ontology-studio|automations|transforms)\/[^/]+\/?$/.test(
      pathname,
    ) ||
    /^\/projects\/[^/]+\/network\/workspaces\/[^/]+\/?$/.test(pathname)
  );
}

/** Keep the active project in sync with the URL.
 *
 * Deep links (a chat shared from another project, a publication URL,
 * etc.) can land the user on ``/projects/{X}/...`` while
 * ``activeProjectId`` is still ``Y`` from their last session. The
 * conversation list, breadcrumb, and sidebar links all key off the
 * active project, so without this they'd render the wrong project's
 * data right under the URL pointing at a different one. */
function useSyncActiveProjectFromUrl() {
  const { pathname } = useLocation();
  const { activeProjectId, projects, switchProject } = useActiveProject();
  useEffect(() => {
    const match = pathname.match(PROJECT_ID_PATTERN);
    if (!match) return;
    const urlProjectId = match[1];
    if (urlProjectId === activeProjectId) return;
    // If the project list is already loaded, avoid switching to a
    // known-inaccessible id. Otherwise trust the route id immediately
    // so project-scoped deep links don't wait on the full project list.
    if (projects.length > 0 && !projects.some((p) => p.id === urlProjectId)) {
      return;
    }
    switchProject(urlProjectId);
  }, [pathname, activeProjectId, projects, switchProject]);
}

export function WorkspaceLayout() {
  const { user } = useAuth();
  return (
    <LibraryCreateActivity key={user?.user_id}>
      <WorkspaceLayoutContents />
    </LibraryCreateActivity>
  );
}

function WorkspaceLayoutContents() {
  const { t: i18nT } = useI18n();
  const { activeProjectId } = useActiveProject();
  const { pathname } = useLocation();
  useSyncActiveProjectFromUrl();
  const focusedInfoRoute = isAssetInfoRoute(pathname);
  const initialConversationLoad =
    pathname === "/research" || pathname.endsWith("/research")
      ? "eager"
      : "manual";

  if (focusedInfoRoute) {
    return (
      <AppNavigationHistoryProvider>
        <div className="h-screen w-screen overflow-hidden">
          <a
            href="#main-content"
            className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-background focus:px-3 focus:py-2 focus:text-sm focus:shadow-md focus:ring-2 focus:ring-ring"
          >
            {i18nT("Skip to main content")}
          </a>
          <div className="flex h-full flex-col overflow-hidden">
            <DeferredBroadcastBanner
              projectId={activeProjectId}
              initialDelayMs={BROADCAST_INITIAL_DELAY_MS}
            />
            <TopBar />
            <main
              id="main-content"
              className="min-h-0 flex-1 overflow-y-auto p-2"
            >
              <ErrorBoundary>
                <Outlet />
              </ErrorBoundary>
            </main>
          </div>
        </div>
      </AppNavigationHistoryProvider>
    );
  }

  return (
    <AppNavigationHistoryProvider>
      <Suspense fallback={<WorkspaceShellSkeleton />}>
        <LazyFullWorkspaceShell
          activeProjectId={activeProjectId}
          initialConversationLoad={initialConversationLoad}
          broadcastInitialDelayMs={BROADCAST_INITIAL_DELAY_MS}
        />
      </Suspense>
    </AppNavigationHistoryProvider>
  );
}

function WorkspaceShellSkeleton() {
  return (
    <div className="grid h-screen w-screen grid-cols-[3.25rem_minmax(0,1fr)] overflow-hidden bg-background lg:grid-cols-[12rem_minmax(0,1fr)]">
      <aside className="border-r border-border bg-muted/20 p-2">
        <div className="mb-3 h-8 w-full animate-pulse rounded-md border border-border/30 bg-muted/80" />
        <div className="space-y-2">
          {Array.from({ length: 6 }, (_, index) => (
            <div
              key={index}
              className="h-7 animate-pulse rounded-sm border border-border/30 bg-muted/70"
            />
          ))}
        </div>
      </aside>
      <div className="flex min-w-0 flex-col overflow-hidden">
        <div className="flex h-11 items-center gap-2 border-b border-border px-3">
          <div className="h-7 w-40 max-w-[45vw] animate-pulse rounded-sm border border-border/30 bg-muted/80" />
          <div className="ml-auto h-7 w-24 animate-pulse rounded-sm border border-border/30 bg-muted/70" />
        </div>
        <main className="flex-1 overflow-hidden p-2">
          <div className="h-full animate-pulse rounded-sm border border-border/30 bg-muted/30" />
        </main>
      </div>
    </div>
  );
}
