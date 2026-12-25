/**
 * Single source of truth for "create a new artifact" UX.
 *
 * The chat-pane ``WorkspaceLauncher`` "Open a workspace" picker consumes
 * this registry. It
 *    Iterates only specs with a ``picker`` block, lists existing rows,
 *    and creates new ones via the same ``action`` dispatch.
 *
 * Gallery-level actions, including the generic file upload, live in
 * ``PROJECT_WORKSPACE_CREATE_SPECS`` instead. They are not workspace
 * types and must not be added here just to appear in the gallery.
 */

import { type Icon as TablerIcon } from "@tabler/icons-react";
import { apiFetch } from "@/api/client";
import type { WorkspaceType } from "@/hooks/useWorkspaceTabs";
import {
  PROJECT_WORKSPACE_CREATE_SPECS,
  type BlankFormKind,
  type ProjectWorkspaceCreateAction,
} from "@/modules/workspace/projectWorkspaceCreateActions";
import { ASSET_KIND_LOGOS, WORKSPACE_KIND_LOGOS } from "./runtimeLogos";
import { defineSourceText, defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

function createAction(id: string): ProjectWorkspaceCreateAction {
  const spec = PROJECT_WORKSPACE_CREATE_SPECS.find((item) => item.id === id);
  if (!spec) {
    throw new Error(
      defineSourceText("Missing workspace create action for {value0}", {
        value0: id,
      }),
    );
  }
  return spec.action;
}

/** Kinds the shared ``NameNewItemDialog`` can mint with just a
 *  name. Excludes spreadsheet (needs DataTable source), transform
 *  (has its own editor page), datatable (CSV upload), publication
 *  (derived from a source workspace).
 *
 *  Constrained to a subset of ``WorkspaceKind`` so adding a new
 *  blank-creatable kind here without registering it in
 *  ``WORKSPACE_CRUD`` (which ``createWorkspaceByKind`` dispatches
 *  through) breaks the build instead of crashing at runtime. */
export type { BlankFormKind };
export type CreateAction = ProjectWorkspaceCreateAction;

export interface CreateRowSummary {
  id: string;
  label: LocalizedText;
}

export interface CreateKindPickerBinding {
  /** WorkspaceType the chat panel mounts for this kind. */
  workspaceType: NonNullable<WorkspaceType>;
  /** Lists existing rows of this kind for the chat picker. */
  list: (projectId: string, signal: AbortSignal) => Promise<CreateRowSummary[]>;
  /** Builds the seed payload the chat-pane workspace component reads. */
  openData: (id: string) => Record<string, unknown>;
}

export interface CreateKindSpec {
  /** Stable identity used in React keys and ``data-testid`` attrs. */
  id: string;
  /** Dropdown menu-item label, e.g. "Spreadsheet". */
  label: LocalizedText;
  /** Picker section header, e.g. "Spreadsheets". */
  pluralLabel: LocalizedText;
  /** Create tile caption in the launcher, always "New …", e.g. "New spreadsheet". */
  newButtonLabel: LocalizedText;
  icon: TablerIcon;
  action: CreateAction;
  /** Present iff the kind is mountable in the chat-pane workspace
   *  picker. Kinds without a picker remain available through the
   *  Library's create menu only. */
  picker?: CreateKindPickerBinding;
}

export const CREATE_REGISTRY: ReadonlyArray<CreateKindSpec> = [
  {
    id: "network",
    label: defineText("Network workspace"),
    pluralLabel: defineText("Network analysis"),
    newButtonLabel: defineText("New network"),
    icon: WORKSPACE_KIND_LOGOS.network,
    action: createAction("network"),
    picker: {
      workspaceType: "network",
      list: async (projectId, signal) => {
        const rows = await apiFetch<Array<{ id: string; name: string }>>(
          `/network/workspaces?project_id=${projectId}`,
          { signal },
        );
        return rows.map((r) => ({ id: r.id, label: r.name }));
      },
      openData: (id) => ({ workspace_id: id }),
    },
  },
  {
    id: "document_workspace",
    label: defineText("Doc"),
    pluralLabel: defineText("Documents"),
    newButtonLabel: defineText("New document"),
    icon: WORKSPACE_KIND_LOGOS.document_workspace,
    action: createAction("document_workspace"),
    picker: {
      workspaceType: "document_workspace",
      list: async (projectId, signal) => {
        // The endpoint pages at most 500 rows; read every page so search
        // in the launcher covers every document.
        const pageSize = 500;
        const rows: Array<{
          id: string;
          name?: string | null;
          title?: string | null;
        }> = [];
        for (let offset = 0; ; offset += pageSize) {
          const page = await apiFetch<typeof rows>(
            `/projects/${projectId}/document-workspaces?include_body=false&limit=${pageSize}&offset=${offset}`,
            { signal },
          );
          rows.push(...page);
          if (page.length < pageSize) break;
        }
        return rows.map((r) => ({
          id: r.id,
          label: r.name ?? r.title ?? defineSourceText("Untitled"),
        }));
      },
      openData: (id) => ({ workspace_id: id }),
    },
  },
  {
    id: "video",
    label: defineText("Video"),
    pluralLabel: defineText("Videos"),
    newButtonLabel: defineText("New video"),
    icon: WORKSPACE_KIND_LOGOS.video,
    action: createAction("video"),
    picker: {
      workspaceType: "video",
      list: async (projectId, signal) => {
        const rows = await apiFetch<Array<{ id: string; name: string }>>(
          `/video-workspaces?project_id=${projectId}`,
          { signal },
        );
        return rows.map((r) => ({ id: r.id, label: r.name }));
      },
      openData: (id) => ({ workspace_id: id }),
    },
  },
  {
    id: "spreadsheet",
    label: defineText("Spreadsheet"),
    pluralLabel: defineText("Spreadsheets"),
    newButtonLabel: defineText("New spreadsheet"),
    icon: WORKSPACE_KIND_LOGOS.spreadsheet,
    action: createAction("spreadsheet"),
    picker: {
      workspaceType: "spreadsheet",
      list: async (projectId, signal) => {
        const rows = await apiFetch<Array<{ id: string; name: string }>>(
          `/spreadsheet-workspaces?project_id=${projectId}`,
          { signal },
        );
        return rows.map((r) => ({ id: r.id, label: r.name }));
      },
      openData: (id) => ({ workspace_id: id }),
    },
  },
  {
    id: "transform",
    label: defineText("SQL transform"),
    pluralLabel: defineText("Transforms"),
    newButtonLabel: defineText("New SQL transform"),
    icon: WORKSPACE_KIND_LOGOS.transform,
    action: createAction("transform"),
    picker: {
      workspaceType: "transform",
      list: async (projectId, signal) => {
        const rows = await apiFetch<
          Array<{ id: string; display_name: string }>
        >(`/projects/${projectId}/transforms`, { signal });
        return rows.map((r) => ({ id: r.id, label: r.display_name }));
      },
      openData: (id) => ({ workspace_id: id }),
    },
  },
  {
    id: "workflow_automation",
    label: defineText("Pipeline"),
    pluralLabel: defineText("Pipelines"),
    newButtonLabel: defineText("New pipeline"),
    icon: WORKSPACE_KIND_LOGOS.workflow_automation,
    action: createAction("workflow_automation"),
    picker: {
      workspaceType: "workflow_automation",
      list: async (projectId, signal) => {
        const { listManagedPipelineDefinitions } =
          await import("@/modules/pipelines/managedPipelineDefinitionsApi");
        // Every project pipeline, the same set the Library lists. Pipelines
        // created through the API carry no workspace kind, so filtering on
        // it hid them here.
        const rows = await listManagedPipelineDefinitions(projectId, { signal });
        return rows.map((r) => ({ id: r.id, label: r.name }));
      },
      openData: (id) => ({ workspace_id: id }),
    },
  },
  {
    id: "app",
    label: defineText("App"),
    pluralLabel: defineText("Apps"),
    newButtonLabel: defineText("New React app"),
    icon: WORKSPACE_KIND_LOGOS.app,
    action: createAction("app"),
    picker: {
      workspaceType: "app",
      list: async (projectId, signal) => {
        const rows = await apiFetch<Array<{ id: string; name: string }>>(
          `/app-workspaces?project_id=${projectId}`,
          { signal },
        );
        return rows.map((row) => ({ id: row.id, label: row.name }));
      },
      openData: (id) => ({ workspace_id: id }),
    },
  },
  {
    id: "model",
    label: defineText("AI model"),
    pluralLabel: defineText("AI models"),
    newButtonLabel: defineText("New model"),
    icon: WORKSPACE_KIND_LOGOS.model,
    action: createAction("model"),
    picker: {
      workspaceType: "model_studio",
      list: async (projectId) => [
        { id: projectId, label: defineSourceText("Model Workspace") },
      ],
      openData: (id) => ({ workspace_id: id }),
    },
  },
  {
    id: "python_transform",
    label: defineText("Python transform"),
    pluralLabel: defineText("Python transforms"),
    newButtonLabel: defineText("New Python transform"),
    icon: ASSET_KIND_LOGOS.transform,
    action: createAction("python_transform"),
  },
];

/** Subset used by the chat picker — preserves declaration order so
 *  the section ordering stays stable when the registry is extended. */
export function getPickerSpecs(): ReadonlyArray<CreateKindSpec> {
  return CREATE_REGISTRY.filter((s) => s.picker !== undefined);
}
