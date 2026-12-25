import { lazy } from "react";
import { Navigate, Route, useSearchParams } from "react-router-dom";
import { RequireAdmin } from "@/components/layout/RequireAdmin";
import { RequireAuth } from "@/components/layout/RequireAuth";
import { systemOnly } from "@/modules/admin/adminAccess";
import { ENTERPRISE_ADMIN_ROUTES } from "@/modules/enterprise/adminRoutes";
import {
  AdminAlertChannels,
  AdminAccessControl,
  AdminClearances,
  AdminApiKeys,
  AdminAssetHealth,
  AdminAssetRestore,
  AdminAssets,
  AdminAuditDestinations,
  AdminAuditLog,
  AdminBackups,
  AdminBroadcast,
  AdminComplianceControls,
  AdminComplianceEvidence,
  AdminComplianceFlags,
  AdminCustomFields,
  AdminDashboard,
  AdminDrDashboard,
  AdminEdgeTypes,
  AdminEmbeds,
  AdminGlossary,
  AdminGroups,
  AdminGuests,
  AdminFreeSignups,
  AdminIntegrations,
  AdminLayout,
  AdminModels,
  AdminObservability,
  AdminProjects,
  AdminAI,
  AdminProviders,
  AdminQualityRules,
  AdminTenantConfig,
  AdminRealtime,
  AdminRetentionPolicies,
  AdminSLO,
  AdminScheduledTasks,
  AdminSearch,
  AdminSecurityReview,
  AdminStorage,
  AdminSystemHealth,
  AdminUsage,
  AdminModelCompute,
  AdminUserNotifications,
  AdminWebhooks,
  CorpusFoundryPage,
  ManagedDeploymentsPage,
  OntologyStudioLauncher,
  SystemConfig,
  UserManagement,
} from "@/appRouteComponents";

const LazyManifestProvider = lazy(() =>
  import("@/providers/ManifestProvider").then((module) => ({
    default: module.ManifestProvider,
  })),
);

// Legacy ontology routes redirect into their consolidated shell
// (/admin/ontology-vocabulary or /admin/ontology-curation), carrying any
// existing query string (for example project_id) along.
function RedirectToAdminTab({ page, tab }: { page: string; tab: string }) {
  const [searchParams] = useSearchParams();
  const params = new URLSearchParams(searchParams);
  params.set("tab", tab);
  return <Navigate to={`${page}?${params.toString()}`} replace />;
}

export function AdminRouteEntries({
  internalControlPlaneEnabled,
}: {
  internalControlPlaneEnabled: boolean;
}) {
  return (
    <>
      {internalControlPlaneEnabled && (
        <>
          <Route
            path="/foundry/corpus"
            element={
              <RequireAuth>
                <RequireAdmin rule={systemOnly}>
                  <CorpusFoundryPage />
                </RequireAdmin>
              </RequireAuth>
            }
          />
          <Route
            path="/foundry/managed-deployments"
            element={
              <RequireAuth>
                <RequireAdmin rule={systemOnly}>
                  <ManagedDeploymentsPage />
                </RequireAdmin>
              </RequireAuth>
            }
          />
        </>
      )}

      <Route
        element={
          <RequireAuth>
            <RequireAdmin>
              <AdminLayout />
            </RequireAdmin>
          </RequireAuth>
        }
      >
        <Route path="/admin" element={<AdminDashboard />} />
        <Route path="/admin/system" element={<AdminSystemHealth />} />
        <Route path="/admin/realtime" element={<AdminRealtime />} />
        <Route path="/admin/projects" element={<AdminProjects />} />
        <Route path="/admin/asset-health" element={<AdminAssetHealth />} />
        <Route path="/admin/assets" element={<AdminAssets />} />
        <Route path="/admin/storage" element={<AdminStorage />} />
        <Route path="/admin/quality-rules" element={<AdminQualityRules />} />
        <Route path="/admin/tenant-config" element={<AdminTenantConfig />} />
        <Route path="/admin/glossary" element={<AdminGlossary />} />
        <Route path="/admin/users" element={<UserManagement />} />
        <Route path="/admin/guests" element={<AdminGuests />} />
        <Route path="/admin/free-requests" element={<AdminFreeSignups />} />
        <Route
          path="/admin/users/:userId/notifications"
          element={<AdminUserNotifications />}
        />
        <Route path="/admin/ai" element={<AdminAI />} />
        <Route path="/admin/providers" element={<AdminProviders />} />
        <Route path="/admin/models" element={<AdminModels />} />
        <Route
          path="/admin/asset-custom-fields"
          element={<AdminCustomFields />}
        />
        <Route path="/admin/backups" element={<AdminBackups />} />
        <Route path="/admin/dr" element={<AdminDrDashboard />} />
        <Route path="/admin/asset-restore" element={<AdminAssetRestore />} />
        <Route path="/admin/audit" element={<AdminAuditLog />} />
        <Route
          path="/admin/audit-destinations"
          element={<AdminAuditDestinations />}
        />
        <Route path="/admin/evidence" element={<AdminComplianceEvidence />} />
        <Route
          path="/admin/compliance-controls"
          element={<AdminComplianceControls />}
        />
        <Route
          path="/admin/security-review"
          element={<AdminSecurityReview />}
        />
        <Route
          path="/admin/compliance-flags"
          element={<AdminComplianceFlags />}
        />
        <Route
          path="/admin/retention-policies"
          element={
            <LazyManifestProvider>
              <AdminRetentionPolicies />
            </LazyManifestProvider>
          }
        />
        <Route path="/admin/broadcast" element={<AdminBroadcast />} />
        <Route path="/admin/api-keys" element={<AdminApiKeys />} />
        <Route path="/admin/embeds" element={<AdminEmbeds />} />
        {ENTERPRISE_ADMIN_ROUTES}
        <Route path="/admin/groups" element={<AdminGroups />} />
        <Route path="/admin/access-control" element={<AdminAccessControl />} />
        <Route path="/admin/clearances" element={<AdminClearances />} />
        <Route path="/admin/webhooks" element={<AdminWebhooks />} />
        <Route path="/admin/usage" element={<AdminUsage />} />
        <Route path="/admin/model-compute" element={<AdminModelCompute />} />
        <Route
          path="/admin/scheduled-tasks"
          element={<AdminScheduledTasks />}
        />
        <Route path="/admin/slo" element={<AdminSLO />} />
        <Route path="/admin/observability" element={<AdminObservability />} />
        <Route path="/admin/search" element={<AdminSearch />} />
        <Route path="/admin/config" element={<SystemConfig />} />
        <Route path="/admin/integrations" element={<AdminIntegrations />} />
        {/* The admin ontology shells are gone; the Ontology Studio
            workspace owns the surface. These routes keep every legacy
            deep link working by resolving (or creating) the project's
            studio and forwarding with the equivalent section/tab. */}
        <Route
          path="/admin/ontology-studio"
          element={<OntologyStudioLauncher />}
        />
        <Route
          path="/admin/ontology-vocabulary"
          element={<OntologyStudioLauncher legacyShell="vocabulary" />}
        />
        <Route
          path="/admin/ontology-curation"
          element={<OntologyStudioLauncher legacyShell="curation" />}
        />
        <Route
          path="/admin/entity-types"
          element={
            <RedirectToAdminTab
              page="/admin/ontology-vocabulary"
              tab="entity-types"
            />
          }
        />
        <Route
          path="/admin/relationship-types"
          element={
            <RedirectToAdminTab
              page="/admin/ontology-vocabulary"
              tab="relationship-types"
            />
          }
        />
        <Route path="/admin/edge-types" element={<AdminEdgeTypes />} />
        <Route
          path="/admin/entity-resolution"
          element={
            <RedirectToAdminTab
              page="/admin/ontology-curation"
              tab="duplicates"
            />
          }
        />
        <Route
          path="/admin/entity-graph-revisions"
          element={
            <RedirectToAdminTab
              page="/admin/ontology-curation"
              tab="revisions"
            />
          }
        />
        <Route
          path="/admin/ontology-fact-review"
          element={
            <RedirectToAdminTab page="/admin/ontology-curation" tab="facts" />
          }
        />
        <Route
          path="/admin/ontology-snapshots"
          element={
            <RedirectToAdminTab
              page="/admin/ontology-vocabulary"
              tab="snapshots"
            />
          }
        />
        <Route
          path="/admin/ontology-completeness"
          element={<OntologyStudioLauncher legacyShell="completeness" />}
        />
        <Route
          path="/admin/ontology-owl"
          element={
            <RedirectToAdminTab
              page="/admin/ontology-vocabulary"
              tab="import-export"
            />
          }
        />
        <Route
          path="/admin/ontology-migration"
          element={
            <RedirectToAdminTab
              page="/admin/ontology-vocabulary"
              tab="migrate"
            />
          }
        />
        <Route path="/admin/alert-channels" element={<AdminAlertChannels />} />
      </Route>
    </>
  );
}
