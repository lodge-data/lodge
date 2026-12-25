import { apiFetch } from "@/api/client";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export type {
  ArtifactSeededConversation,
  SeededConversation,
} from "./conversationOpenApi";
export {
  openArtifactInNewChat,
  openWorkspaceInNewChat,
} from "./conversationOpenApi";
export type { CreateWorkspaceInput } from "./workspaceCrudApi";
export {
  createWorkspaceByKind,
  deletePublication,
  deleteWorkspaceByKind,
  renameWorkspaceByKind,
} from "./workspaceCrudApi";

export type PublicationVisibility = "org" | "personal";

export const PUBLISHABLE_SOURCE_TYPES = [
  "network",
  "document_workspace",
  "spreadsheet",
  "transform",
] as const;

export type PublicationSourceType = (typeof PUBLISHABLE_SOURCE_TYPES)[number];

export interface PublishedDataset {
  id: string;
  project_id: string;
  source_type: PublicationSourceType;
  source_id: string | null;
  source_name_at_publish: string;
  published_by: string;
  visibility: PublicationVisibility;
  label: string;
  description: string | null;
  schema_version: number;
  created_at: string;
  updated_at: string;
  parent_publication_id: string | null;
  descendant_count: number;
  source_kind?: string | null;
}

export interface PinnedVersionInfo {
  version_id: string;
  version_number: number;
  captured_at: string;
  asset_kind: string;
  label: string | null;
}

export interface PublicationLineage {
  current: PublishedDataset;
  ancestors: PublishedDataset[];
  children: PublishedDataset[];
  siblings: PublishedDataset[];
}

export interface CreatePublicationBody {
  source_type: PublicationSourceType;
  source_id: string;
  visibility: PublicationVisibility;
  label: string;
  description?: string | null;
  from_conversation_id?: string | null;
}

export async function createPublication(
  projectId: string,
  body: CreatePublicationBody,
): Promise<PublishedDataset> {
  return apiFetch<PublishedDataset>(`/projects/${projectId}/publications`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function listPublications(
  projectId: string,
  sourceType?: PublicationSourceType,
): Promise<PublishedDataset[]> {
  const query = sourceType ? `?source_type=${sourceType}` : "";
  return apiFetch<PublishedDataset[]>(
    `/projects/${projectId}/publications${query}`,
  );
}

export async function fetchPublicationLineage(
  publicationId: string,
): Promise<PublicationLineage> {
  return apiFetch<PublicationLineage>(`/publications/${publicationId}/lineage`);
}

// ---------------------------------------------------------------------------
// Unified workspace-artifact surface
// ---------------------------------------------------------------------------

/** Every kind of entity that shows up in the /artifacts gallery. */
export type WorkspaceKind =
  | "network"
  | "document_workspace"
  | "transform"
  | "spreadsheet"
  | "publication"
  | "workflow_automation"
  | "ontology"
  | "app"
  | "model"
  | "video";

const PUBLISHABLE_SOURCE_BY_WORKSPACE_KIND: Partial<
  Record<WorkspaceKind, PublicationSourceType>
> = {
  network: "network",
  document_workspace: "document_workspace",
  transform: "transform",
  spreadsheet: "spreadsheet",
};

export function publicationSourceForWorkspaceKind(
  kind: string | null | undefined,
): PublicationSourceType | null {
  if (!kind) return null;
  return PUBLISHABLE_SOURCE_BY_WORKSPACE_KIND[kind as WorkspaceKind] ?? null;
}

export function isPublishableWorkspaceKind(
  kind: string | null | undefined,
): boolean {
  return publicationSourceForWorkspaceKind(kind) !== null;
}
/** Common card shape used by ArtifactsGalleryPage. Kind-specific fields
 *  are kept on ``raw`` so detail views can downcast when needed without
 *  the card component having to know about every backend model. */
export interface WorkspaceArtifact {
  kind: WorkspaceKind;
  id: string;
  name: string;
  subtitle: LocalizedText | null;
  updated_at: string;
  archived_at?: string | null;
  raw: unknown;
}

interface NetworkWorkspaceRow {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  source_type: "entities" | "mapping";
  mapping_id: string | null;
  settings_json: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  archived_at?: string | null;
}

interface SpreadsheetRow {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  data_source_kind: "datatable" | "document" | "blank";
  data_source_id: string | null;
  source_document_id: string | null;
  created_at: string;
  updated_at: string;
  archived_at?: string | null;
}

export async function listWorkspaceArtifacts(
  projectId: string,
  options: { includeArchived?: boolean } = {},
): Promise<WorkspaceArtifact[]> {
  const params = new URLSearchParams({ project_id: projectId });
  if (options.includeArchived) params.set("include_archived", "true");
  const qs = params.toString();
  const [networks, spreadsheets, publications] = await Promise.all([
    apiFetch<NetworkWorkspaceRow[]>(`/network/workspaces?${qs}`),
    apiFetch<SpreadsheetRow[]>(`/spreadsheet-workspaces?${qs}`),
    listPublications(projectId),
  ]);

  const all: WorkspaceArtifact[] = [];
  for (const n of networks) {
    all.push({
      kind: "network",
      id: n.id,
      name: n.name,
      subtitle:
        n.source_type === "mapping"
          ? defineText("Dataset-backed network")
          : defineText("Entity graph"),
      updated_at: n.updated_at,
      archived_at: n.archived_at ?? null,
      raw: n,
    });
  }
  for (const s of spreadsheets) {
    all.push({
      kind: "spreadsheet",
      id: s.id,
      name: s.name,
      subtitle:
        s.data_source_kind === "datatable"
          ? (s.description ?? defineText("Bound to DataTable"))
          : s.data_source_kind === "document"
            ? (s.description ?? defineText("Source workbook"))
            : (s.description ?? defineText("Blank workbook")),
      updated_at: s.updated_at,
      archived_at: s.archived_at ?? null,
      raw: s,
    });
  }
  for (const p of publications) {
    all.push({
      kind: "publication",
      id: p.id,
      name: p.label,
      subtitle: p.source_name_at_publish,
      updated_at: p.updated_at,
      archived_at: null,
      raw: p,
    });
  }
  // Newest first so recent edits rise to the top across all kinds.
  all.sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  return all;
}
