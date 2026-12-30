import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { RequireAuth } from "@/components/layout/RequireAuth";
import { BillingStateBanner } from "@/components/layout/BillingStateBanner";
import { UpgradeHost } from "@/components/layout/UpgradeHost";
import { LoginMismatchHost } from "@/modules/connections/LoginMismatchHost";
import { BillingStatusProvider } from "@/components/layout/billingStatus";
import { OfflineBanner } from "@/components/layout/OfflineBanner";
import { ViewAsBanner } from "@/modules/viewAs/ViewAsBanner";
import { InlineAssetInfoRouteFallback } from "@/components/layout/InlineAssetInfoRouteFallback";
import { DeferredToaster } from "@/components/ui/deferred-toaster";
import { lazy, Suspense, type ReactElement } from "react";
import { AdminRouteEntries } from "@/AdminRouteEntries";
import {
  AccountSettingsPage,
  ArtifactsRedirect,
  ChangePasswordPage,
  ConfirmEmailChangePage,
  ConnectionEntryPage,
  DataTableInfoPage,
  DataTableOpenRedirectPage,
  DataTablePickRedirectPage,
  DocumentInfoPage,
  DocumentOpenRedirectPage,
  DocumentWorkspaceHubPage,
  EmailSenderSettingsPage,
  EmbedPage,
  EntityInfoPage,
  FileInfoPage,
  VideoInfoPage,
  VideoOpenRedirectPage,
  HomeRedirect,
  LoginPage,
  SetupPage,
  MicrosoftMarketplacePage,
  NetworkHubPage,
  NetworkView,
  NotificationSettingsPage,
  OAuthConsentPage,
  OntologyStudioHubPage,
  AppWorkspaceHubPage,
  AppDataPage,
  OperationsWorkspaceRedirect,
  ProjectApprovalsPage,
  ProjectAppsAccessPage,
  ProjectConnectionsPage,
  ProjectDataPage,
  ProjectLayout,
  ProjectEntryRedirect,
  ProjectMembersPage,
  ProjectModelsPage,
  ProjectSetupPage,
  ProjectAppStorePage,
  ProjectStartFromAppPage,
  ProjectTransformsListPage,
  ProjectWorkspacePage,
  PublicAppPage,
  AppsPage,
  ModelDetailPage,
  PublicationHubPage,
  ResearchRedirect,
  SearchResultsPage,
  SetPasswordPage,
  SharePage,
  SpreadsheetHubPage,
  StatusPage,
  TransformDependencyGraphPage,
  TransformFromFilterPage,
  TransformHubPage,
  WorkflowAutomationHubPage,
  BranchesPage,
  WelcomePage,
  WorkspaceLayout,
  VideoWorkspaceHubPage,
} from "@/appRouteComponents";
import { ActiveProjectProvider } from "@/hooks/useActiveProject";
import { AnalyticsProvider } from "@/lib/analytics/AnalyticsProvider";
import { AuthProvider } from "@/providers/AuthProvider";
import { ConfirmProvider } from "@/providers/ConfirmProvider";
import { ThemeProvider } from "@/providers/ThemeProvider";
import { CommandPaletteProvider } from "@/modules/search/CommandPaletteProvider";
import { ValueSourceMenuProvider } from "@/modules/lineage/valueSource/ValueSourceMenuProvider";
import { DeferredBrandingEffects } from "@/components/layout/DeferredBrandingEffects";
import { CustomDomainLandingGate } from "@/components/CustomDomainLandingGate";
import { ProjectBranchProvider } from "@/modules/branches/ProjectBranchProvider";
import { ResearchRoute } from "@/pages/ResearchRoute";

const WorkspaceStandalonePage = lazy(() =>
  import("@/pages/WorkspaceStandalonePage").then((module) => ({
    default: module.WorkspaceStandalonePage,
  })),
);
const AppViewAsPage = lazy(() =>
  import("@/pages/AppViewAsPage").then((module) => ({
    default: module.AppViewAsPage,
  })),
);
const AppRunPage = lazy(() =>
  import("@/pages/AppRunPage").then((module) => ({
    default: module.AppRunPage,
  })),
);

const LazyManifestProvider = lazy(() =>
  import("@/providers/ManifestProvider").then((module) => ({
    default: module.ManifestProvider,
  })),
);

function isAssetInfoRoute(pathname: string): boolean {
  return (
    /^\/projects\/[^/]+\/(?:documents|files|videos|tables|entities)\/[^/]+\/?$/.test(
      pathname,
    ) ||
    /^\/projects\/[^/]+\/(?:document-workspaces|video-workspaces|publications|spreadsheet|operations-workspaces|ontology-studio|automations|transforms|apps)\/[^/]+\/?$/.test(
      pathname,
    ) ||
    /^\/projects\/[^/]+\/network\/workspaces\/[^/]+\/?$/.test(pathname)
  );
}

function RouteFallback() {
  if (isAssetInfoRoute(window.location.pathname)) {
    return <InlineAssetInfoRouteFallback />;
  }
  return <div className="h-full min-h-24 bg-background" aria-busy="true" />;
}

function withManifest(element: ReactElement) {
  return <LazyManifestProvider>{element}</LazyManifestProvider>;
}

const INTERNAL_CONTROL_PLANE_ENABLED =
  import.meta.env.VITE_INTERNAL_CONTROL_PLANE_ENABLED === "true";

function isPublicCapabilityRoute(pathname: string): boolean {
  return /^\/(?:(?:embed|share|a)\/[^/]+|apps)\/?$/.test(pathname);
}

function withLodgeTheme(element: ReactElement) {
  return (
    <ThemeProvider>
      <Suspense fallback={<RouteFallback />}>{element}</Suspense>
    </ThemeProvider>
  );
}

function PublicCapabilityApp() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/embed/:token" element={withLodgeTheme(<EmbedPage />)} />
        <Route path="/share/:token" element={withLodgeTheme(<SharePage />)} />
        {/* A published app themes its own page: the viewer's light or dark
            choice, or the mode its publisher pinned. */}
        {/* Every app the person can open, outside the platform's chrome. */}
        <Route path="/apps" element={withLodgeTheme(<AppsPage />)} />
        <Route
          path="/a/:token"
          element={
            <Suspense fallback={<RouteFallback />}>
              <PublicAppPage />
            </Suspense>
          }
        />
      </Routes>
    </BrowserRouter>
  );
}

export default function App() {
  if (isPublicCapabilityRoute(window.location.pathname)) {
    return <PublicCapabilityApp />;
  }
  return (
    <CustomDomainLandingGate>
      <SignedInApp />
    </CustomDomainLandingGate>
  );
}

function SignedInApp() {
  return (
    <BrowserRouter>
      <ThemeProvider>
        <AuthProvider>
          <BillingStatusProvider>
            <ConfirmProvider>
              <ActiveProjectProvider>
                <AnalyticsProvider />
                <ProjectBranchProvider>
                  {/* The value menu (and its lineage dialog) renders signed-in views: it
                    needs the session, router, theme and selected branch like any page. */}
                  <ValueSourceMenuProvider>
                    <CommandPaletteProvider>
                      <DeferredBrandingEffects />
                      <Suspense fallback={<RouteFallback />}>
                        <Routes>
                          <Route path="/login" element={<LoginPage />} />
                          <Route path="/setup" element={<SetupPage />} />
                          <Route
                            path="/set-password"
                            element={<SetPasswordPage />}
                          />
                          <Route
                            path="/change-password"
                            element={
                              <RequireAuth>
                                <ChangePasswordPage />
                              </RequireAuth>
                            }
                          />
                          <Route
                            path="/confirm-email"
                            element={<ConfirmEmailChangePage />}
                          />
                          <Route path="/status" element={<StatusPage />} />
                          <Route
                            path="/marketplace/microsoft"
                            element={<MicrosoftMarketplacePage />}
                          />
                          <Route
                            path="/oauth/authorize"
                            element={
                              <RequireAuth>
                                <OAuthConsentPage />
                              </RequireAuth>
                            }
                          />
                          <Route
                            path="/connections/:connectorType/connect/:projectId?"
                            element={
                              <RequireAuth>
                                <ConnectionEntryPage
                                  key="connect"
                                  action="connect"
                                />
                              </RequireAuth>
                            }
                          />
                          <Route
                            path="/connections/:connectorType/disconnect/:projectId?"
                            element={
                              <RequireAuth>
                                <ConnectionEntryPage
                                  key="disconnect"
                                  action="disconnect"
                                />
                              </RequireAuth>
                            }
                          />

                          <Route
                            path="/projects/:projectId/welcome"
                            element={
                              <RequireAuth>
                                <WelcomePage />
                              </RequireAuth>
                            }
                          />
                          <Route
                            path="/projects/:projectId/apps/:workspaceId/run"
                            element={
                              <RequireAuth>
                                <AppRunPage />
                              </RequireAuth>
                            }
                          />
                          <Route
                            path="/projects/:projectId/apps/:workspaceId/view-as"
                            element={
                              <RequireAuth>
                                <AppViewAsPage />
                              </RequireAuth>
                            }
                          />

                          {/* Workspace (researcher view) */}
                          <Route
                            element={
                              <RequireAuth>
                                <WorkspaceLayout />
                              </RequireAuth>
                            }
                          >
                            {/* Sign-in landing: the project home launchpad.
                            /research stays one click away in the sub-nav. */}
                            <Route index element={<HomeRedirect />} />
                            {/* Top-level /research and /artifacts bounce
                            to the active project's scoped URL so the
                            project sub-nav actually renders. Each project is its own
                            data-isolated workspace; the URL should
                            reflect that. */}
                            <Route
                              path="/research"
                              element={<ResearchRedirect />}
                            />
                            <Route
                              path="/artifacts"
                              element={<ArtifactsRedirect />}
                            />
                            <Route
                              path="/search"
                              element={<SearchResultsPage />}
                            />
                            <Route
                              path="/settings/account"
                              element={<AccountSettingsPage />}
                            />
                            <Route
                              path="/settings/notifications"
                              element={<NotificationSettingsPage />}
                            />
                            <Route
                              path="/settings/email-sender"
                              element={<EmailSenderSettingsPage />}
                            />
                            <Route
                              path="/projects/:projectId/research"
                              element={<ResearchRoute />}
                            />
                            {/* Asset-detail pages (document/entity/table)
                            already have their own back-link header
                            via AssetInfoLayout; they intentionally
                            skip the sub-nav so the focused asset
                            view isn't competing for chrome. */}
                            <Route
                              path="/projects/:projectId/documents/:assetId/open"
                              element={<DocumentOpenRedirectPage />}
                            />
                            <Route
                              path="/projects/:projectId/documents/:assetId"
                              element={<DocumentInfoPage />}
                            />
                            <Route
                              path="/projects/:projectId/files/:assetId"
                              element={<FileInfoPage />}
                            />
                            <Route
                              path="/projects/:projectId/videos/:assetId"
                              element={<VideoInfoPage />}
                            />
                            <Route
                              path="/projects/:projectId/videos/:assetId/open"
                              element={<VideoOpenRedirectPage />}
                            />
                            <Route
                              path="/projects/:projectId/video-workspaces/:workspaceId"
                              element={withManifest(<VideoWorkspaceHubPage />)}
                            />
                            <Route
                              path="/projects/:projectId/document-workspaces/:workspaceId"
                              element={withManifest(
                                <DocumentWorkspaceHubPage />,
                              )}
                            />
                            <Route
                              path="/projects/:projectId/document-workspaces/:workspaceId/edit"
                              element={
                                <WorkspaceStandalonePage kind="document_workspace" />
                              }
                            />
                            <Route
                              path="/projects/:projectId/entities/:assetId"
                              element={<EntityInfoPage />}
                            />
                            <Route
                              path="/projects/:projectId/tables/:assetId"
                              element={<DataTableInfoPage />}
                            />
                            {/* Datatable pick-mode redirector. Forwards
                            cite-pick params to a spreadsheet workspace
                            bound to the table -- see
                            ``DataTablePickRedirectPage``. Registered
                            ABOVE generic asset routes so the suffix
                            ``/pick`` doesn't collide with an assetId. */}
                            <Route
                              path="/projects/:projectId/tables/:assetId/pick"
                              element={<DataTablePickRedirectPage />}
                            />
                            <Route
                              path="/projects/:projectId/tables/:assetId/open"
                              element={<DataTableOpenRedirectPage />}
                            />
                            <Route
                              path="/projects/:projectId/network"
                              element={<NetworkView />}
                            />
                            {/* Workspace hub pages — list linked chats +
                            snapshots + per-kind stats. The artifacts
                            gallery routes through these instead of
                            eagerly minting a fresh chat on every
                            workspace click. ``:workspaceId`` is the
                            same id every meta.detailPath
                            (assetKindMeta.ts) emits. */}
                            <Route
                              path="/projects/:projectId/network/workspaces/:workspaceId"
                              element={withManifest(<NetworkHubPage />)}
                            />
                            <Route
                              path="/projects/:projectId/publications/:workspaceId"
                              element={withManifest(<PublicationHubPage />)}
                            />
                            <Route
                              path="/projects/:projectId/publications/:publicationId/standalone"
                              element={
                                <WorkspaceStandalonePage kind="publication" />
                              }
                            />
                            <Route
                              path="/projects/:projectId/spreadsheet/:workspaceId"
                              element={withManifest(<SpreadsheetHubPage />)}
                            />
                            {/* Retired kind: the Operations workspace folded
                            into Ontology Studio and the migration preserved
                            every id, so old links still resolve. */}
                            <Route
                              path="/projects/:projectId/operations-workspaces/:workspaceId"
                              element={<OperationsWorkspaceRedirect />}
                            />
                            <Route
                              path="/projects/:projectId/ontology-studio/:workspaceId"
                              element={withManifest(<OntologyStudioHubPage />)}
                            />
                            <Route
                              path="/projects/:projectId/apps/:workspaceId"
                              element={withManifest(<AppWorkspaceHubPage />)}
                            />
                            <Route
                              path="/projects/:projectId/apps/:workspaceId/data"
                              element={<AppDataPage />}
                            />
                            <Route
                              path="/projects/:projectId/automations/:workspaceId"
                              element={withManifest(
                                <WorkflowAutomationHubPage />,
                              )}
                            />
                            {/* Preserve existing workspace editor links. */}
                            <Route
                              path="/projects/:projectId/workspaces/:type/:workspaceId/standalone"
                              element={<WorkspaceStandalonePage />}
                            />
                            {/* Sub-nav-bearing project pages: render the
                            ProjectSubNav once via ProjectLayout, so
                            switching tabs doesn't unmount the nav and
                            the outer chrome doesn't shift between
                            pages. Each page renders only its own
                          content + padding. */}
                            <Route element={<ProjectLayout />}>
                              <Route
                                path="/projects/:projectId"
                                element={<ProjectEntryRedirect />}
                              />
                              <Route
                                path="/projects/:projectId/home"
                                element={
                                  <Navigate
                                    to="../workspace"
                                    relative="path"
                                    replace
                                  />
                                }
                              />
                              <Route
                                path="/projects/:projectId/setup"
                                element={<ProjectSetupPage />}
                              />
                              <Route
                                path="/projects/:projectId/store"
                                element={<ProjectAppStorePage />}
                              />
                              <Route
                                path="/projects/:projectId/start"
                                element={<ProjectStartFromAppPage />}
                              />
                              <Route
                                path="/projects/:projectId/workspace"
                                element={<ProjectWorkspacePage />}
                              />
                              <Route
                                path="/projects/:projectId/data"
                                element={<ProjectDataPage />}
                              />
                              <Route
                                path="/projects/:projectId/transforms"
                                element={<ProjectTransformsListPage />}
                              />
                              <Route
                                path="/projects/:projectId/models"
                                element={<ProjectModelsPage />}
                              />
                              <Route
                                path="/projects/:projectId/models/:modelId"
                                element={<ModelDetailPage />}
                              />
                              <Route
                                path="/projects/:projectId/transforms/new-filter"
                                element={<TransformFromFilterPage />}
                              />
                              <Route
                                path="/projects/:projectId/transforms/graph"
                                element={<TransformDependencyGraphPage />}
                              />
                              {/* Per-transform detail must come AFTER the
                              static segments above (``new-filter`` /
                              ``graph``) so React Router doesn't match
                              them as a transform_id.
                              Hub page lists linked chats + snapshot
                              history; ``/edit`` opens workspace tabs.
                              The agent workspace pane uses
                              ``TransformEditor`` directly via
                              ``TransformWorkspace`` (no URL). */}
                              <Route
                                path="/projects/:projectId/transforms/:workspaceId"
                                element={withManifest(<TransformHubPage />)}
                              />
                              <Route
                                path="/projects/:projectId/transforms/:workspaceId/edit"
                                element={
                                  <WorkspaceStandalonePage kind="transform" />
                                }
                              />
                              <Route
                                path="/projects/:projectId/members"
                                element={<ProjectMembersPage />}
                              />
                              <Route
                                path="/projects/:projectId/approvals"
                                element={<ProjectApprovalsPage />}
                              />
                              <Route
                                path="/projects/:projectId/app-access"
                                element={<ProjectAppsAccessPage />}
                              />
                              <Route
                                path="/projects/:projectId/connections"
                                element={<ProjectConnectionsPage />}
                              />
                              <Route
                                path="/projects/:projectId/branches"
                                element={<BranchesPage />}
                              />
                            </Route>
                          </Route>
                          {AdminRouteEntries({
                            internalControlPlaneEnabled:
                              INTERNAL_CONTROL_PLANE_ENABLED,
                          })}

                          <Route
                            path="*"
                            element={<Navigate to="/research" replace />}
                          />
                        </Routes>
                      </Suspense>
                      <OfflineBanner />
                      <BillingStateBanner />
                      <UpgradeHost />
                      <LoginMismatchHost />
                      <ViewAsBanner />
                      <DeferredToaster position="bottom-right" />
                    </CommandPaletteProvider>
                  </ValueSourceMenuProvider>
                </ProjectBranchProvider>
              </ActiveProjectProvider>
            </ConfirmProvider>
          </BillingStatusProvider>
        </AuthProvider>
      </ThemeProvider>
    </BrowserRouter>
  );
}
