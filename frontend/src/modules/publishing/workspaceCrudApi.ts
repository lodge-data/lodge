import { defineSourceText } from "@/lib/i18n";
import { apiFetch } from "@/api/client";
import { libraryFolderHeaders } from "@/api/libraryFolder";
import type { WorkspaceKind } from "./api";
import { renameWorkspaceAsset } from "./workspaceKindAssets";

export interface CreateWorkspaceInput {
  kind: Exclude<WorkspaceKind, "publication" | "transform" | "model" | "video">;
  project_id: string;
  name: string;
  network_source?: "entities" | "mapping";
  mapping_id?: string;
  library_folder_id?: string;
}

interface WorkspaceCrudHandlers {
  create: (input: CreateWorkspaceInput) => Promise<{ id: string }>;
  rename: (id: string, name: string) => Promise<void>;
  delete: (id: string) => Promise<void>;
}

const RENAME_NOT_SUPPORTED = (kind: WorkspaceKind) => async () => {
  throw new Error(
    defineSourceText("{value0} workspaces cannot be renamed", { value0: kind }),
  );
};

const CREATE_NOT_SUPPORTED = (kind: WorkspaceKind) => async () => {
  throw new Error(
    defineSourceText("{value0} workspaces cannot be created via this flow", {
      value0: kind,
    }),
  );
};

export async function deletePublication(publicationId: string): Promise<void> {
  await apiFetch<void>(`/publications/${publicationId}`, { method: "DELETE" });
}

const WORKSPACE_CRUD: Record<WorkspaceKind, WorkspaceCrudHandlers> = {
  network: {
    create: ({
      project_id,
      name,
      network_source,
      mapping_id,
      library_folder_id,
    }) =>
      apiFetch<{ id: string }>(`/network/workspaces`, {
        method: "POST",
        headers: libraryFolderHeaders(library_folder_id),
        body: JSON.stringify({
          project_id,
          name,
          source_type: network_source ?? "entities",
          mapping_id: mapping_id ?? null,
        }),
      }),
    rename: renameWorkspaceAsset("network"),
    delete: (id) =>
      apiFetch<void>(`/network/workspaces/${id}`, { method: "DELETE" }),
  },
  document_workspace: {
    create: ({ project_id, name, library_folder_id }) =>
      apiFetch<{ id: string }>(`/projects/${project_id}/document-workspaces`, {
        method: "POST",
        headers: libraryFolderHeaders(library_folder_id),
        body: JSON.stringify({ name }),
      }),
    rename: renameWorkspaceAsset("document_workspace"),
    delete: (id) =>
      apiFetch<void>(`/document-workspaces/${id}`, { method: "DELETE" }),
  },
  transform: {
    create: CREATE_NOT_SUPPORTED("transform"),
    rename: renameWorkspaceAsset("transform"),
    delete: (id) => apiFetch<void>(`/transforms/${id}`, { method: "DELETE" }),
  },
  workflow_automation: {
    create: ({ project_id, name, library_folder_id }) =>
      apiFetch<{ id: string }>(`/admin/pipelines/definitions`, {
        method: "POST",
        headers: libraryFolderHeaders(library_folder_id),
        body: JSON.stringify({
          project_id,
          name,
          status: "draft",
          workspace_kind: "workflow_automation",
          nodes: [],
          triggers: [
            {
              trigger_key: "manual",
              trigger_type: "manual",
              display_name: defineSourceText("Manual run"),
              config: {},
            },
          ],
        }),
      }),
    rename: renameWorkspaceAsset("workflow_automation"),
    delete: (id) =>
      apiFetch<void>(`/admin/pipelines/definitions/${id}`, {
        method: "DELETE",
      }),
  },
  spreadsheet: {
    create: CREATE_NOT_SUPPORTED("spreadsheet"),
    rename: renameWorkspaceAsset("spreadsheet"),
    delete: (id) =>
      apiFetch<void>(`/spreadsheet-workspaces/${id}`, { method: "DELETE" }),
  },
  ontology: {
    create: CREATE_NOT_SUPPORTED("ontology"),
    rename: RENAME_NOT_SUPPORTED("ontology"),
    delete: async () => {
      throw new Error(
        defineSourceText("The Data Map belongs to the project"),
      );
    },
  },
  app: {
    create: ({ project_id, name, library_folder_id }) =>
      apiFetch<{ id: string }>(`/app-workspaces`, {
        method: "POST",
        headers: libraryFolderHeaders(library_folder_id),
        body: JSON.stringify({ project_id, name }),
      }),
    rename: renameWorkspaceAsset("app"),
    delete: (id) =>
      apiFetch<void>(`/app-workspaces/${id}`, { method: "DELETE" }),
  },
  model: {
    create: CREATE_NOT_SUPPORTED("model"),
    rename: renameWorkspaceAsset("model"),
    delete: (id) =>
      apiFetch<void>(`/assets/model/${id}/archive`, { method: "POST" }),
  },
  video: {
    create: CREATE_NOT_SUPPORTED("video"),
    rename: renameWorkspaceAsset("video"),
    delete: (id) =>
      apiFetch<void>(`/video-workspaces/${id}`, { method: "DELETE" }),
  },
  publication: {
    create: CREATE_NOT_SUPPORTED("publication"),
    rename: RENAME_NOT_SUPPORTED("publication"),
    delete: deletePublication,
  },
};

export async function createWorkspaceByKind(
  input: CreateWorkspaceInput,
): Promise<{ id: string }> {
  return WORKSPACE_CRUD[input.kind].create(input);
}

export async function renameWorkspaceByKind(
  kind: WorkspaceKind,
  id: string,
  name: string,
): Promise<void> {
  return WORKSPACE_CRUD[kind].rename(id, name);
}

export async function deleteWorkspaceByKind(
  kind: WorkspaceKind,
  id: string,
): Promise<void> {
  return WORKSPACE_CRUD[kind].delete(id);
}
