import { lazy } from "react";

import { lazyNamed } from "@/lazyNamed";

export const ConnectionEntryPage = lazy(() =>
  import("@/pages/ConnectionEntryPage").then((module) => ({
    default: module.ConnectionEntryPage,
  })),
);

export const AdminLayout = lazyNamed(
  () => import("@/components/layout/AdminLayout"),
  "AdminLayout",
);
export const WorkspaceLayout = lazyNamed(
  () => import("@/components/layout/WorkspaceLayout"),
  "WorkspaceLayout",
);
export const ProjectLayout = lazyNamed(
  () => import("@/components/layout/ProjectLayout"),
  "ProjectLayout",
);
export const ProjectEntryRedirect = lazyNamed(
  () => import("@/components/layout/ProjectLayout"),
  "ProjectEntryRedirect",
);
export const LoginPage = lazyNamed(
  () => import("@/pages/LoginPage"),
  "LoginPage",
);
export const SetupPage = lazyNamed(
  () => import("@/pages/SetupPage"),
  "SetupPage",
);
export const MicrosoftMarketplacePage = lazyNamed(
  () => import("@/pages/MicrosoftMarketplacePage"),
  "MicrosoftMarketplacePage",
);
export const StatusPage = lazyNamed(
  () => import("@/pages/StatusPage"),
  "StatusPage",
);
export const ChangePasswordPage = lazyNamed(
  () => import("@/pages/ChangePasswordPage"),
  "ChangePasswordPage",
);
export const OAuthConsentPage = lazyNamed(
  () => import("@/pages/OAuthConsentPage"),
  "OAuthConsentPage",
);
export const SetPasswordPage = lazyNamed(
  () => import("@/pages/SetPasswordPage"),
  "SetPasswordPage",
);
export const EmbedPage = lazyNamed(
  () => import("@/pages/EmbedPage"),
  "EmbedPage",
);
export const AppsPage = lazyNamed(
  () => import("@/pages/AppsPage"),
  "AppsPage",
);
export const PublicAppPage = lazyNamed(
  () => import("@/pages/PublicAppPage"),
  "PublicAppPage",
);
export const SharePage = lazyNamed(
  () => import("@/pages/SharePage"),
  "SharePage",
);
export const SearchResultsPage = lazyNamed(
  () => import("@/pages/SearchResultsPage"),
  "SearchResultsPage",
);
export const NotificationSettingsPage = lazyNamed(
  () => import("@/pages/NotificationSettingsPage"),
  "NotificationSettingsPage",
);
export const AccountSettingsPage = lazyNamed(
  () => import("@/pages/AccountSettingsPage"),
  "AccountSettingsPage",
);
export const ConfirmEmailChangePage = lazyNamed(
  () => import("@/pages/ConfirmEmailChangePage"),
  "ConfirmEmailChangePage",
);
export const EmailSenderSettingsPage = lazyNamed(
  () => import("@/pages/EmailSenderSettingsPage"),
  "EmailSenderSettingsPage",
);
export const ArtifactsRedirect = lazyNamed(
  () => import("@/pages/ArtifactsRedirect"),
  "ArtifactsRedirect",
);
export const HomeRedirect = lazyNamed(
  () => import("@/pages/ArtifactsRedirect"),
  "HomeRedirect",
);
export const ResearchRedirect = lazyNamed(
  () => import("@/pages/ArtifactsRedirect"),
  "ResearchRedirect",
);
export const ProjectDataPage = lazyNamed(
  () => import("@/pages/ProjectDataPage"),
  "ProjectDataPage",
);
export const ResearchView = lazyNamed(
  () => import("@/modules/research-agent/ResearchView"),
  "ResearchView",
);
export const DocumentOpenRedirectPage = lazyNamed(
  () => import("@/pages/DocumentOpenRedirectPage"),
  "DocumentOpenRedirectPage",
);
export const DocumentInfoPage = lazyNamed(
  () => import("@/pages/DocumentInfoPage"),
  "DocumentInfoPage",
);
export const FileInfoPage = lazyNamed(
  () => import("@/pages/FileInfoPage"),
  "FileInfoPage",
);
export const VideoInfoPage = lazyNamed(
  () => import("@/pages/VideoInfoPage"),
  "VideoInfoPage",
);
export const VideoOpenRedirectPage = lazyNamed(
  () => import("@/pages/VideoInfoPage"),
  "VideoOpenRedirectPage",
);
export const DocumentWorkspaceHubPage = lazyNamed(
  () => import("@/pages/WorkspaceHubPage"),
  "DocumentWorkspaceHubPage",
);
export const VideoWorkspaceHubPage = lazyNamed(
  () => import("@/pages/WorkspaceHubPage"),
  "VideoWorkspaceHubPage",
);
export const DocumentWorkspaceEditorPage = lazyNamed(
  () => import("@/modules/document-workspaces/DocumentWorkspaceEditorPage"),
  "DocumentWorkspaceEditorPage",
);
export const EntityInfoPage = lazyNamed(
  () => import("@/pages/EntityInfoPage"),
  "EntityInfoPage",
);
export const DataTableInfoPage = lazyNamed(
  () => import("@/pages/DataTableInfoPage"),
  "DataTableInfoPage",
);
export const DataTablePickRedirectPage = lazyNamed(
  () => import("@/pages/DataTablePickRedirectPage"),
  "DataTablePickRedirectPage",
);
export const DataTableOpenRedirectPage = lazyNamed(
  () => import("@/pages/DataTablePickRedirectPage"),
  "DataTableOpenRedirectPage",
);
export const NetworkView = lazyNamed(
  () => import("@/modules/network-analysis/NetworkView"),
  "NetworkView",
);
export const NetworkHubPage = lazyNamed(
  () => import("@/pages/WorkspaceHubPage"),
  "NetworkHubPage",
);
export const PublicationHubPage = lazyNamed(
  () => import("@/pages/WorkspaceHubPage"),
  "PublicationHubPage",
);
export const PublicationStandalonePage = lazyNamed(
  () => import("@/pages/PublicationStandalonePage"),
  "PublicationStandalonePage",
);
export const SpreadsheetHubPage = lazyNamed(
  () => import("@/pages/WorkspaceHubPage"),
  "SpreadsheetHubPage",
);
export const OperationsWorkspaceRedirect = lazyNamed(
  () => import("@/modules/ontology-studio/OperationsWorkspaceRedirect"),
  "OperationsWorkspaceRedirect",
);
export const WorkflowAutomationHubPage = lazyNamed(
  () => import("@/pages/WorkspaceHubPage"),
  "WorkflowAutomationHubPage",
);
export const OntologyStudioHubPage = lazyNamed(
  () => import("@/pages/WorkspaceHubPage"),
  "OntologyStudioHubPage",
);
export const AppWorkspaceHubPage = lazyNamed(
  () => import("@/pages/WorkspaceHubPage"),
  "AppWorkspaceHubPage",
);
export const WorkspaceStandalonePage = lazyNamed(
  () => import("@/pages/WorkspaceStandalonePage"),
  "WorkspaceStandalonePage",
);
export const ProjectWorkspacePage = lazyNamed(
  () => import("@/pages/ProjectWorkspacePage"),
  "ProjectWorkspacePage",
);
export const ProjectTransformsListPage = lazyNamed(
  () => import("@/pages/ProjectTransformsListPage"),
  "ProjectTransformsListPage",
);
export const ProjectModelsPage = lazyNamed(
  () => import("@/pages/ProjectModelsPage"),
  "ProjectModelsPage",
);
export const ModelDetailPage = lazyNamed(
  () => import("@/pages/ModelDetailPage"),
  "ModelDetailPage",
);
export const TransformFromFilterPage = lazyNamed(
  () => import("@/pages/TransformFromFilterPage"),
  "TransformFromFilterPage",
);
export const TransformDependencyGraphPage = lazyNamed(
  () => import("@/pages/TransformDependencyGraphPage"),
  "TransformDependencyGraphPage",
);
export const TransformHubPage = lazyNamed(
  () => import("@/pages/WorkspaceHubPage"),
  "TransformHubPage",
);
export const TransformDetailPage = lazyNamed(
  () => import("@/pages/TransformDetailPage"),
  "TransformDetailPage",
);
export const ProjectMembersPage = lazyNamed(
  () => import("@/pages/ProjectMembersPage"),
  "ProjectMembersPage",
);
export const ProjectAppStorePage = lazyNamed(
  () => import("@/pages/ProjectAppStorePage"),
  "ProjectAppStorePage",
);
export const ProjectStartFromAppPage = lazyNamed(
  () => import("@/pages/ProjectAppStorePage"),
  "ProjectStartFromAppPage",
);
export const WelcomePage = lazyNamed(
  () => import("@/pages/WelcomePage"),
  "WelcomePage",
);
export const ProjectSetupPage = lazyNamed(
  () => import("@/pages/ProjectSetupPage"),
  "ProjectSetupPage",
);
export const ProjectApprovalsPage = lazyNamed(
  () => import("@/pages/ProjectApprovalsPage"),
  "ProjectApprovalsPage",
);
export const ProjectConnectionsPage = lazyNamed(
  () => import("@/pages/ProjectConnectionsPage"),
  "ProjectConnectionsPage",
);
export const AppDataPage = lazyNamed(
  () => import("@/pages/AppDataPage"),
  "AppDataPage",
);
export const ProjectAppsAccessPage = lazyNamed(
  () => import("@/pages/ProjectAppsAccessPage"),
  "ProjectAppsAccessPage",
);
export const BranchesPage = lazyNamed(
  () => import("@/modules/branches/BranchesPage"),
  "BranchesPage",
);
export const CorpusFoundryPage = lazyNamed(
  () => import("@/modules/foundry/CorpusFoundryPage"),
  "CorpusFoundryPage",
);
export const ManagedDeploymentsPage = lazyNamed(
  () => import("@/modules/foundry/ManagedDeploymentsPage"),
  "ManagedDeploymentsPage",
);
export const AdminDashboard = lazyNamed(
  () => import("@/modules/admin/AdminDashboard"),
  "AdminDashboard",
);
export const AdminSystemHealth = lazyNamed(
  () => import("@/modules/admin/AdminSystemHealth"),
  "AdminSystemHealth",
);
export const AdminRealtime = lazyNamed(
  () => import("@/modules/admin/AdminRealtime"),
  "AdminRealtime",
);
export const AdminProjects = lazyNamed(
  () => import("@/modules/admin/AdminProjects"),
  "AdminProjects",
);
export const AdminAssetHealth = lazyNamed(
  () => import("@/modules/admin/AdminAssetHealth"),
  "AdminAssetHealth",
);
export const AdminAssets = lazyNamed(
  () => import("@/modules/admin/AdminAssets"),
  "AdminAssets",
);
export const AdminStorage = lazyNamed(
  () => import("@/modules/admin/AdminStorage"),
  "AdminStorage",
);
export const AdminQualityRules = lazyNamed(
  () => import("@/modules/admin/AdminQualityRules"),
  "AdminQualityRules",
);
export const AdminTenantConfig = lazyNamed(
  () => import("@/modules/admin/AdminTenantConfig"),
  "AdminTenantConfig",
);
export const AdminGlossary = lazyNamed(
  () => import("@/modules/admin/AdminGlossary"),
  "AdminGlossary",
);
export const UserManagement = lazyNamed(
  () => import("@/modules/admin/UserManagement"),
  "UserManagement",
);
export const AdminFreeSignups = lazyNamed(
  () => import("@/modules/admin/AdminFreeSignups"),
  "AdminFreeSignups",
);
export const AdminUserNotifications = lazyNamed(
  () => import("@/modules/admin/AdminUserNotifications"),
  "AdminUserNotifications",
);
export const AdminAI = lazyNamed(() => import("@/modules/admin/ai/AdminAI"), "AdminAI");
export const AdminProviders = lazyNamed(
  () => import("@/modules/admin/AdminProviders"),
  "AdminProviders",
);
export const AdminModels = lazyNamed(
  () => import("@/modules/admin/AdminModels"),
  "AdminModels",
);
export const AdminCustomFields = lazyNamed(
  () => import("@/modules/admin/AdminCustomFields"),
  "AdminCustomFields",
);
export const AdminBackups = lazyNamed(
  () => import("@/modules/admin/AdminBackups"),
  "AdminBackups",
);
export const AdminDrDashboard = lazyNamed(
  () => import("@/modules/admin/AdminDrDashboard"),
  "AdminDrDashboard",
);
export const AdminAssetRestore = lazyNamed(
  () => import("@/modules/admin/AdminAssetRestore"),
  "AdminAssetRestore",
);
export const AdminAuditLog = lazyNamed(
  () => import("@/modules/admin/AdminAuditLog"),
  "AdminAuditLog",
);
export const AdminAuditDestinations = lazyNamed(
  () => import("@/modules/admin/AdminAuditDestinations"),
  "AdminAuditDestinations",
);
export const AdminComplianceEvidence = lazyNamed(
  () => import("@/modules/admin/AdminComplianceEvidence"),
  "AdminComplianceEvidence",
);
export const AdminComplianceControls = lazyNamed(
  () => import("@/modules/admin/AdminComplianceControls"),
  "AdminComplianceControls",
);
export const AdminSecurityReview = lazyNamed(
  () => import("@/modules/admin/AdminSecurityReview"),
  "AdminSecurityReview",
);
export const AdminComplianceFlags = lazyNamed(
  () => import("@/modules/admin/AdminComplianceFlags"),
  "AdminComplianceFlags",
);
export const AdminRetentionPolicies = lazyNamed(
  () => import("@/modules/admin/AdminRetentionPolicies"),
  "AdminRetentionPolicies",
);
export const AdminBroadcast = lazyNamed(
  () => import("@/modules/admin/AdminBroadcast"),
  "AdminBroadcast",
);
export const AdminApiKeys = lazyNamed(
  () => import("@/modules/admin/AdminApiKeys"),
  "AdminApiKeys",
);
export const AdminEmbeds = lazyNamed(
  () => import("@/modules/admin/AdminEmbeds"),
  "AdminEmbeds",
);
export const AdminGroups = lazyNamed(
  () => import("@/modules/admin/AdminGroups"),
  "AdminGroups",
);
export const AdminClearances = lazyNamed(
  () => import("@/modules/admin/AdminClearances"),
  "AdminClearances",
);
export const AdminAccessControl = lazyNamed(
  () => import("@/modules/admin/AdminAccessControl"),
  "AdminAccessControl",
);
export const AdminWebhooks = lazyNamed(
  () => import("@/modules/admin/AdminWebhooks"),
  "AdminWebhooks",
);
export const AdminUsage = lazyNamed(
  () => import("@/modules/admin/AdminUsage"),
  "AdminUsage",
);
export const AdminModelCompute = lazyNamed(
  () => import("@/modules/admin/AdminModelCompute"),
  "AdminModelCompute",
);
export const AdminScheduledTasks = lazyNamed(
  () => import("@/modules/admin/AdminScheduledTasks"),
  "AdminScheduledTasks",
);
export const AdminSLO = lazyNamed(
  () => import("@/modules/admin/AdminSLO"),
  "AdminSLO",
);
export const AdminObservability = lazyNamed(
  () => import("@/modules/admin/AdminObservability"),
  "AdminObservability",
);
export const AdminSearch = lazyNamed(
  () => import("@/modules/admin/AdminSearch"),
  "AdminSearch",
);
export const SystemConfig = lazyNamed(
  () => import("@/modules/admin/SystemConfig"),
  "SystemConfig",
);
export const AdminIntegrations = lazyNamed(
  () => import("@/modules/admin/AdminIntegrations"),
  "AdminIntegrations",
);
// Direct lazy() (not lazyNamed) so the launcher's `legacyShell` prop keeps
// its type through the lazy boundary.
export const OntologyStudioLauncher = lazy(() =>
  import("@/modules/ontology-studio/OntologyStudioLauncher").then((module) => ({
    default: module.OntologyStudioLauncher,
  })),
);
export const AdminEdgeTypes = lazyNamed(
  () => import("@/modules/admin/AdminEdgeTypes"),
  "AdminEdgeTypes",
);
export const AdminAlertChannels = lazyNamed(
  () => import("@/modules/admin/AdminAlertChannels"),
  "AdminAlertChannels",
);

export const AdminGuests = lazyNamed(
  () => import("@/modules/admin/AdminGuests"),
  "AdminGuests",
);
