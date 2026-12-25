import { apiFetch } from "@/api/client";
import type { WorkspaceType } from "@/hooks/useWorkspaceTabs";

export type WorkspaceSnapshotKind =
  | "network"
  | "document_workspace"
  | "transform"
  | "spreadsheet"
  | "workflow_automation"
  | "ontology"
  | "app"
  | "model_studio"
  | "publication"
  | "video";

export interface WorkspaceSnapshotRow {
  id: string;
  workspace_kind: WorkspaceSnapshotKind;
  workspace_id: string;
  state: Record<string, unknown>;
  conversation_id: string | null;
  message_id: string | null;
  created_by: string | null;
  created_at: string;
}

export interface CreateSnapshotBody {
  workspace_kind: WorkspaceSnapshotKind;
  workspace_id: string;
  state: Record<string, unknown>;
  conversation_id?: string | null;
  message_id?: string | null;
}

/**
 * Append a snapshot to a workspace's arrow history. Fire-and-forget
 * from ResearchView on each commit; failures are logged but do not
 * block UI updates (local React history remains the source of truth
 * for the current session).
 */
export async function createWorkspaceSnapshot(
  body: CreateSnapshotBody,
): Promise<WorkspaceSnapshotRow> {
  return apiFetch<WorkspaceSnapshotRow>(`/workspace-snapshots`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/**
 * Load a workspace's arrow history oldest-first. Called on workspace
 * open so the client-side arrow nav resumes where any previous chat
 * left off.
 */
export async function listWorkspaceSnapshots(
  kind: WorkspaceSnapshotKind,
  workspaceId: string,
  limit = 100,
): Promise<WorkspaceSnapshotRow[]> {
  const params = new URLSearchParams({
    workspace_kind: kind,
    workspace_id: workspaceId,
    limit: String(limit),
  });
  return apiFetch<WorkspaceSnapshotRow[]>(`/workspace-snapshots?${params}`);
}

/**
 * Pull ``{kind, id}`` out of an in-memory workspace state so the
 * snapshot API has the server reference to point at. Returns null
 * when the workspace isn't a tracked entity (charts and tables are
 * transient views that aren't stored).
 *
 * Publication mode is a view on top of a live workspace type; it's
 * detected first so arrow-history snapshots from a chat seeded from
 * an artifact stay keyed under (publication, pub_id) instead of
 * mingling with the underlying live workspace's snapshot log.
 */
export function workspaceRefFromState(
  type: WorkspaceType,
  data: Record<string, unknown> | null,
): { kind: WorkspaceSnapshotKind; id: string } | null {
  if (!type || !data) return null;
  if (data.kind === "publication") {
    const pubId = data.publication_id;
    if (typeof pubId === "string" && pubId.length > 0)
      return { kind: "publication", id: pubId };
  }
  if (type === "network") {
    const id = (data.workspace_id ?? data.networkWorkspaceId) as
      string | undefined;
    if (typeof id === "string" && id.length > 0) return { kind: "network", id };
  }
  if (type === "document_workspace") {
    const id = (data.workspace_id ?? data.workspaceId) as string | undefined;
    if (typeof id === "string" && id.length > 0)
      return { kind: "document_workspace", id };
  }
  if (type === "transform") {
    const id = (data.transform_id ?? data.transformId ?? data.workspace_id) as
      string | undefined;
    if (typeof id === "string" && id.length > 0)
      return { kind: "transform", id };
  }
  if (type === "spreadsheet") {
    const id = (data.workspace_id ?? data.workspaceId) as string | undefined;
    if (typeof id === "string" && id.length > 0)
      return { kind: "spreadsheet", id };
  }
  if (type === "ontology") {
    const id = (data.workspace_id ?? data.workspaceId) as string | undefined;
    if (typeof id === "string" && id.length > 0)
      return { kind: "ontology", id };
  }
  if (type === "app") {
    const id = (data.workspace_id ?? data.workspaceId) as string | undefined;
    if (typeof id === "string" && id.length > 0) return { kind: "app", id };
  }
  if (type === "model_studio") {
    const id = (data.workspace_id ?? data.workspaceId) as string | undefined;
    if (typeof id === "string" && id.length > 0)
      return { kind: "model_studio", id };
  }
  if (type === "video") {
    const id = (data.workspace_id ?? data.workspaceId) as string | undefined;
    if (typeof id === "string" && id.length > 0) return { kind: "video", id };
  }
  return null;
}
