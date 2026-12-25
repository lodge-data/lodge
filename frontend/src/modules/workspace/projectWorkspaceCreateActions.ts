import type { WorkspaceKind } from "@/modules/publishing/api";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export type BlankFormKind = Extract<
  WorkspaceKind,
  "network" | "document_workspace" | "workflow_automation" | "app"
>;

/** Workspace kinds that cannot be minted blank because they are bound
 *  to a source asset: a spreadsheet seeds from a DataTable, and a Video
 *  workspace is bound to a Video (the backend registry marks the kind
 *  ``creatable=False`` and keeps one workspace per Video per branch).
 *  For these, "new" means picking the source. */
export type SourceBoundWorkspaceKind = "spreadsheet" | "video";

/** What the shared name prompt shows before an item is created. */
export interface NewItemNaming {
  title: LocalizedText;
  defaultName: LocalizedText;
}

/** Naming for each kind created from just a name. */
export const BLANK_FORM_NAMING: Record<BlankFormKind, NewItemNaming> = {
  network: {
    title: defineText("New network workspace"),
    defaultName: defineText("Untitled network"),
  },
  document_workspace: {
    title: defineText("New document"),
    defaultName: defineText("Untitled document"),
  },
  workflow_automation: {
    title: defineText("New pipeline"),
    defaultName: defineText("Untitled pipeline"),
  },
  app: {
    title: defineText("New React app"),
    defaultName: defineText("Untitled React app"),
  },
};

export type CreateAndNavigateAction = {
  mode: "create-and-navigate";
  naming: NewItemNaming;
  createPath: string;
  createBody: (projectId: string, name: string) => Record<string, unknown>;
  redirectPath: (projectId: string, newId: string) => string;
};

export type ProjectWorkspaceCreateAction =
  | { mode: "blank-form"; kind: BlankFormKind }
  | CreateAndNavigateAction
  | { mode: "upload-files" }
  | { mode: "open-model-studio" }
  | { mode: "pick-source"; targetKind: SourceBoundWorkspaceKind }
  /** Opens the app template catalog and binding form. */
  | { mode: "install-app-template" };

/** A gallery dialog a create entry opens instead of creating directly. One
 *  is open at a time, so hosts hold ``ProjectWorkspaceDialog | null``. */
export type ProjectWorkspaceDialog = "upload" | "install-app-template";

export interface ProjectWorkspaceCreateSpec {
  id: string;
  label: LocalizedText;
  action: ProjectWorkspaceCreateAction;
  /** The create entry whose mark this one borrows when it makes an existing
   *  kind another way: an app installed from a template is an app. */
  iconKind?: string;
}

export const PROJECT_WORKSPACE_CREATE_SPECS: ReadonlyArray<ProjectWorkspaceCreateSpec> =
  [
    {
      id: "upload",
      label: defineText("Upload files"),
      action: { mode: "upload-files" },
    },
    {
      id: "network",
      label: defineText("Network workspace"),
      action: { mode: "blank-form", kind: "network" },
    },
    {
      id: "document_workspace",
      label: defineText("Doc"),
      action: { mode: "blank-form", kind: "document_workspace" },
    },
    {
      id: "video",
      label: defineText("Video"),
      action: { mode: "pick-source", targetKind: "video" },
    },
    {
      id: "spreadsheet",
      label: defineText("Spreadsheet"),
      action: { mode: "pick-source", targetKind: "spreadsheet" },
    },
    {
      id: "transform",
      label: defineText("SQL transform"),
      action: {
        mode: "create-and-navigate",
        naming: {
          title: defineText("New SQL transform"),
          defaultName: defineText("Untitled SQL transform"),
        },
        createPath: "/transforms",
        createBody: (projectId, name) => ({
          project_id: projectId,
          display_name: name,
          kind: "sql",
        }),
        redirectPath: (projectId, id) =>
          `/projects/${projectId}/transforms/${id}/edit`,
      },
    },
    {
      id: "workflow_automation",
      label: defineText("Pipeline"),
      action: { mode: "blank-form", kind: "workflow_automation" },
    },
    {
      id: "app",
      label: defineText("App"),
      action: { mode: "blank-form", kind: "app" },
    },
    {
      id: "app_template",
      label: defineText("App from template"),
      action: { mode: "install-app-template" },
      iconKind: "app",
    },
    {
      id: "model",
      label: defineText("AI model"),
      action: { mode: "open-model-studio" },
    },
    {
      id: "python_transform",
      label: defineText("Python transform"),
      action: {
        mode: "create-and-navigate",
        naming: {
          title: defineText("New Python transform"),
          defaultName: defineText("Untitled Python transform"),
        },
        createPath: "/transforms",
        createBody: (projectId, name) => ({
          project_id: projectId,
          display_name: name,
          kind: "python",
        }),
        redirectPath: (projectId, id) =>
          `/projects/${projectId}/transforms/${id}/edit`,
      },
    },
  ];
