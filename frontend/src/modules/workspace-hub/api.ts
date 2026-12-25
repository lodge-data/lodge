import { apiFetch } from "@/api/client";
import type { ConversationSummary } from "@/providers/ConversationsProvider";

/** Workspace kinds the hub page handles — same set as
 * ``WorkspaceKind`` in the publishing module, restated here so
 * this adapter doesn't import from a sibling module just for the
 * type alias. */
export type HubKind =
  | "network"
  | "document_workspace"
  | "transform"
  | "spreadsheet"
  | "publication"
  | "workflow_automation"
  | "ontology"
  | "app"
  | "video";

/** Snapshot row, mirroring ``backend.models.workspace_snapshot
 * .WorkspaceSnapshotRead``. ``state`` is opaque from this layer's
 * point of view — kind-specific renderers downcast when extracting
 * counts. */
export interface WorkspaceSnapshot {
  id: string;
  workspace_kind: HubKind;
  workspace_id: string;
  state: Record<string, unknown>;
  conversation_id: string | null;
  message_id: string | null;
  created_by: string | null;
  created_at: string;
}

/** ``GET /workspace-snapshots?workspace_kind=...&workspace_id=...``.
 * The backend orders newest-first; we keep the response order. */
export async function listWorkspaceSnapshots(
  kind: HubKind,
  workspaceId: string,
  options: { limit?: number; signal?: AbortSignal } = {},
): Promise<WorkspaceSnapshot[]> {
  const qs = new URLSearchParams({
    workspace_kind: kind,
    workspace_id: workspaceId,
    limit: String(options.limit ?? 20),
  });
  return apiFetch<WorkspaceSnapshot[]>(
    `/workspace-snapshots?${qs.toString()}`,
    { signal: options.signal },
  );
}

/** Conversations linked to a workspace via either
 * ``seeded_workspace_id`` or any open / previously-open tab in
 * ``conversation_workspace_tabs``. The ``workspace_id`` filter on
 * ``/research/conversations`` does the OR server-side; the response
 * carries ``message_count`` and ``last_message_at`` from a batched
 * aggregate. */
export async function listLinkedConversations(
  projectId: string,
  workspaceId: string,
  signal?: AbortSignal,
): Promise<ConversationSummary[]> {
  const qs = new URLSearchParams({
    project_id: projectId,
    workspace_id: workspaceId,
  });
  return apiFetch<ConversationSummary[]>(
    `/research/conversations?${qs.toString()}`,
    { signal },
  );
}

/** Common metadata shape every workspace kind exposes. Each per-kind
 * read endpoint returns more than this — but the hub page only needs
 * the four common fields plus a kind-specific stats blob, so we
 * normalize down here rather than threading every per-kind type
 * through the page. */
export interface WorkspaceMeta {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  created_at: string;
  updated_at: string;
  body_text?: string | null;
  /** Discriminator the hub uses to pick a per-kind extras renderer. */
  kind: HubKind;
}

// Each kind's GET endpoint shapes the response slightly differently
// (transform calls the name field "display_name", publication calls
// it "label").
// The Record below encapsulates per-kind URL + response normalization;
// adding a new HubKind to the Literal forces a new entry here at
// compile time.
type MetaFetcher = (
  workspaceId: string,
  signal?: AbortSignal,
) => Promise<Omit<WorkspaceMeta, "kind">>;

const META_FETCHERS: Record<HubKind, MetaFetcher> = {
  network: async (id, signal) => {
    const r = await apiFetch<{
      id: string;
      project_id: string;
      name: string;
      description: string | null;
      created_at: string;
      updated_at: string;
    }>(`/network/workspaces/${id}`, { signal });
    return r;
  },
  document_workspace: async (id, signal) => {
    const r = await apiFetch<{
      id: string;
      project_id: string;
      name: string;
      description: string | null;
      materialized_text_preview: string;
      materialized_text_length: number;
      created_at: string;
      updated_at: string;
    }>(`/document-workspaces/${id}/summary`, { signal });
    return {
      id: r.id,
      project_id: r.project_id,
      name: r.name,
      description: r.description,
      created_at: r.created_at,
      updated_at: r.updated_at,
      body_text: r.materialized_text_preview,
    };
  },
  transform: async (id, signal) => {
    const r = await apiFetch<{
      id: string;
      project_id: string;
      display_name: string;
      description: string | null;
      created_at: string;
      updated_at: string;
    }>(`/transforms/${id}`, { signal });
    return {
      id: r.id,
      project_id: r.project_id,
      name: r.display_name,
      description: r.description,
      created_at: r.created_at,
      updated_at: r.updated_at,
    };
  },
  spreadsheet: async (id, signal) => {
    const r = await apiFetch<{
      id: string;
      project_id: string;
      name: string;
      description: string | null;
      created_at: string;
      updated_at: string;
    }>(`/spreadsheet-workspaces/${id}`, { signal });
    return {
      id: r.id,
      project_id: r.project_id,
      name: r.name,
      description: r.description,
      created_at: r.created_at,
      updated_at: r.updated_at,
    };
  },
  publication: async (id, signal) => {
    const r = await apiFetch<{
      id: string;
      project_id: string;
      label: string;
      description: string | null;
      created_at: string;
      updated_at: string;
    }>(`/publications/${id}`, { signal });
    return {
      id: r.id,
      project_id: r.project_id,
      name: r.label,
      description: r.description,
      created_at: r.created_at,
      updated_at: r.updated_at,
    };
  },
  workflow_automation: async (id, signal) => {
    const r = await apiFetch<{
      id: string;
      project_id: string;
      name: string;
      description: string | null;
      created_at: string;
      updated_at: string;
    }>(`/admin/pipelines/definitions/${id}`, { signal });
    return {
      id: r.id,
      project_id: r.project_id,
      name: r.name,
      description: r.description,
      created_at: r.created_at,
      updated_at: r.updated_at,
    };
  },
  ontology: async (id, signal) => {
    const r = await apiFetch<{
      id: string;
      project_id: string;
      name: string;
      description: string | null;
      created_at: string;
      updated_at: string;
    }>(`/ontology-workspaces/${id}`, { signal });
    return {
      id: r.id,
      project_id: r.project_id,
      name: r.name,
      description: r.description,
      created_at: r.created_at,
      updated_at: r.updated_at,
    };
  },
  app: async (id, signal) => {
    const row = await apiFetch<{
      id: string;
      project_id: string;
      name: string;
      description: string | null;
      created_at: string;
      updated_at: string;
    }>(`/app-workspaces/${id}`, { signal });
    return row;
  },
  video: async (id, signal) => {
    const row = await apiFetch<{
      id: string;
      project_id: string;
      name: string;
      description: string | null;
      transcript_text: string;
      created_at: string;
      updated_at: string;
    }>(`/video-workspaces/${id}`, { signal });
    return {
      id: row.id,
      project_id: row.project_id,
      name: row.name,
      description: row.description,
      created_at: row.created_at,
      updated_at: row.updated_at,
      body_text: row.transcript_text,
    };
  },
};

/** Fetch a workspace's common metadata. Per-kind GETs live at
 * different prefixes; the Record above does the routing + per-kind
 * response normalization. */
export async function fetchWorkspaceMeta(
  kind: HubKind,
  workspaceId: string,
  signal?: AbortSignal,
): Promise<WorkspaceMeta> {
  const meta = await META_FETCHERS[kind](workspaceId, signal);
  return { ...meta, kind };
}
