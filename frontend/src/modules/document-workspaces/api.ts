import { apiFetch } from "@/api/client";

export type DocumentWorkspaceFormat =
  | "blocknote_json"
  | "tiptap_json"
  | "markdown"
  | "plain_text"
  | "docx";

export interface DocumentWorkspaceRead {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  source_document_id: string | null;
  source_document_version_id: string | null;
  content_format: DocumentWorkspaceFormat;
  materialized_text: string;
  // Renamed from ``materialized_json`` in backend migration 0187.
  // Preserved BlockNote-era JSON; new code should not read this field —
  // the docx blob is the source of truth.
  legacy_blocknote_json: Record<string, unknown>;
  settings_json: Record<string, unknown>;
  created_by: string | null;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export interface DocumentWorkspaceCreate {
  source_document_id?: string | null;
  name?: string | null;
  description?: string | null;
  content_format?: DocumentWorkspaceFormat;
  materialized_text?: string | null;
  // ``legacy_blocknote_json`` is read-only post-cutover. Tolerated in
  // create bodies for backward-compatibility with pre-cutover seed
  // payloads; new callers should omit it.
  legacy_blocknote_json?: Record<string, unknown> | null;
  settings_json?: Record<string, unknown> | null;
}

export interface AssetVersionRead {
  id: string;
  asset_kind: string;
  asset_id: string;
  version_number: number;
  snapshot: Record<string, unknown>;
  label: string | null;
  created_at: string;
}

export interface DocumentWorkspaceAttachmentRead {
  id: string;
  workspace_id: string;
  project_id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  uploaded_by: string | null;
  created_at: string;
  updated_at: string;
  url: string;
}

export async function openDocumentWorkspaceForSource(
  projectId: string,
  sourceDocumentId: string,
): Promise<DocumentWorkspaceRead> {
  return apiFetch<DocumentWorkspaceRead>(
    `/projects/${projectId}/document-workspaces/open-source/${sourceDocumentId}`,
    { method: "POST" },
  );
}

export async function getDocumentWorkspace(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<DocumentWorkspaceRead> {
  return apiFetch<DocumentWorkspaceRead>(
    `/document-workspaces/${workspaceId}`,
    {
      signal,
    },
  );
}

// ---------------------------------------------------------------------------
// Collabora edit-session
//
// The CollaboraEditor (the LibreOffice-backed editor that replaces
// BlockNote in iteration 7's big-bang cutover) calls these to bootstrap
// the iframe. ``createEditSession`` runs once per mount; the editor arms
// a refresh timer at ``access_token_ttl - 10m`` and calls
// ``refreshEditSession`` to mint a replacement before the original
// expires. Backend mounts these under /api/document-workspaces, served
// by ``backend/api/document_workspace_edit_sessions.py``.
// ---------------------------------------------------------------------------

export interface EditSessionRead {
  /** Public Collabora ``cool.html`` URL — what the iframe ``src`` points at. */
  cool_url: string;
  /** Absolute URL Collabora WOPI-calls back to. Carried as ``WOPISrc=``. */
  wopi_src: string;
  /** Workspace-scoped JWT Collabora echoes on every WOPI request. */
  access_token: string;
  /** Milliseconds-since-epoch of the token's expiry (Collabora convention). */
  access_token_ttl: number;
  /** ``true`` when the session was minted in read-only mode. */
  view_only: boolean;
}

export async function createEditSession(
  workspaceId: string,
  options: { viewOnly?: boolean; signal?: AbortSignal } = {},
): Promise<EditSessionRead> {
  const params = new URLSearchParams();
  if (options.viewOnly) params.set("view_only", "true");
  const suffix = params.toString() ? `?${params.toString()}` : "";
  return apiFetch<EditSessionRead>(
    `/document-workspaces/${workspaceId}/edit-session${suffix}`,
    {
      method: "POST",
      signal: options.signal,
    },
  );
}

export async function refreshEditSession(
  workspaceId: string,
  options: { viewOnly?: boolean; signal?: AbortSignal } = {},
): Promise<EditSessionRead> {
  const params = new URLSearchParams();
  if (options.viewOnly) params.set("view_only", "true");
  const suffix = params.toString() ? `?${params.toString()}` : "";
  return apiFetch<EditSessionRead>(
    `/document-workspaces/${workspaceId}/edit-session/refresh${suffix}`,
    {
      method: "POST",
      signal: options.signal,
    },
  );
}

