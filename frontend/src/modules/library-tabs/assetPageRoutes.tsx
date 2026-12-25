import { defineSourceText } from "@/lib/i18n";
import type { ReactNode } from "react";
import * as Pages from "@/appRouteComponents";

export interface AssetPageTab {
  tabId: string;
  href: string;
  label: string;
}
export const libraryHref = (projectId: string) =>
  `/projects/${projectId}/workspace`;
const routes: Array<{ path: string; label: string; element: ReactNode }> = [
  {
    path: "workspace",
    label: defineSourceText("Library"),
    element: <Pages.ProjectWorkspacePage />,
  },
  {
    path: "store",
    label: defineSourceText("App store"),
    element: <Pages.ProjectAppStorePage />,
  },
  {
    path: "start",
    label: defineSourceText("Start from an app"),
    element: <Pages.ProjectStartFromAppPage />,
  },
  {
    path: "setup",
    label: defineSourceText("Setup"),
    element: <Pages.ProjectSetupPage />,
  },

  {
    path: "connections",
    label: defineSourceText("Connections"),
    element: <Pages.ProjectConnectionsPage />,
  },
  {
    path: "branches",
    label: defineSourceText("Branches"),
    element: <Pages.BranchesPage />,
  },
  {
    path: "members",
    label: defineSourceText("Members"),
    element: <Pages.ProjectMembersPage />,
  },
  {
    path: "app-access",
    label: defineSourceText("Apps & API access"),
    element: <Pages.ProjectAppsAccessPage />,
  },
  {
    path: "documents/:assetId",
    label: defineSourceText("Document"),
    element: <Pages.DocumentInfoPage />,
  },
  {
    path: "documents/:assetId/open",
    label: defineSourceText("Document"),
    element: <Pages.DocumentOpenRedirectPage />,
  },
  {
    path: "files/:assetId",
    label: defineSourceText("File"),
    element: <Pages.FileInfoPage />,
  },
  {
    path: "videos/:assetId",
    label: defineSourceText("Video"),
    element: <Pages.VideoInfoPage />,
  },
  {
    path: "videos/:assetId/open",
    label: defineSourceText("Video"),
    element: <Pages.VideoOpenRedirectPage />,
  },
  {
    path: "tables/:assetId",
    label: defineSourceText("Data table"),
    element: <Pages.DataTableInfoPage />,
  },
  {
    path: "tables/:assetId/open",
    label: defineSourceText("Data table"),
    element: <Pages.DataTableOpenRedirectPage />,
  },
  {
    path: "tables/:assetId/pick",
    label: defineSourceText("Data table"),
    element: <Pages.DataTablePickRedirectPage />,
  },
  {
    path: "entities/:assetId",
    label: defineSourceText("Entity"),
    element: <Pages.EntityInfoPage />,
  },
  {
    path: "network/workspaces/:workspaceId",
    label: defineSourceText("Network info"),
    element: <Pages.NetworkHubPage />,
  },
  {
    path: "document-workspaces/:workspaceId",
    label: defineSourceText("Document info"),
    element: <Pages.DocumentWorkspaceHubPage />,
  },
  {
    path: "video-workspaces/:workspaceId",
    label: defineSourceText("Video info"),
    element: <Pages.VideoWorkspaceHubPage />,
  },
  {
    path: "publications/:workspaceId",
    label: defineSourceText("Publication info"),
    element: <Pages.PublicationHubPage />,
  },
  {
    path: "spreadsheet/:workspaceId",
    label: defineSourceText("Spreadsheet info"),
    element: <Pages.SpreadsheetHubPage />,
  },
  {
    path: "ontology-studio/:workspaceId",
    label: defineSourceText("Data Map info"),
    element: <Pages.OntologyStudioHubPage />,
  },
  {
    path: "apps/:workspaceId",
    label: defineSourceText("App info"),
    element: <Pages.AppWorkspaceHubPage />,
  },
  {
    path: "apps/:workspaceId/data",
    label: defineSourceText("App data"),
    element: <Pages.AppDataPage />,
  },
  {
    path: "automations/:workspaceId",
    label: defineSourceText("Pipeline info"),
    element: <Pages.WorkflowAutomationHubPage />,
  },
  {
    path: "transforms/:workspaceId",
    label: defineSourceText("Transform info"),
    element: <Pages.TransformHubPage />,
  },
  {
    path: "models/:modelId",
    label: defineSourceText("Model"),
    element: <Pages.ModelDetailPage />,
  },
  {
    path: "network",
    label: defineSourceText("Network"),
    element: <Pages.NetworkView />,
  },
];
export const assetPageRoutes = routes.map((route) => ({
  ...route,
  path: `/projects/:projectId/${route.path}`,
}));
