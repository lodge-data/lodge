/**
 * SpreadsheetWorkspace API client.
 *
 * Mirrors the backend endpoints registered at
 * ``backend/api/spreadsheet_workspace.py``. The
 * ``state_json`` blob is opaque from this layer's view. Realtime
 * cell edits normally flow through the spreadsheet Y.Doc; PATCH is
 * still used for explicit whole-workbook writes such as materialize
 * preflight and source reseeds.
 */

import { apiFetch } from "@/api/client";

export interface SpreadsheetWorkspace {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  data_source_kind: "datatable" | "document" | "blank";
  data_source_id: string | null;
  source_document_id: string | null;
  state_json: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export interface CreateSpreadsheetWorkspaceBody {
  project_id: string;
  name: string;
  description?: string;
  data_source_kind: "datatable" | "document" | "blank";
  data_source_id?: string;
  source_document_id?: string;
}

export interface UpdateSpreadsheetWorkspaceBody {
  name?: string;
  description?: string;
  state_json?: Record<string, unknown>;
}

export interface MaterializeResponse {
  datatable_id: string;
  transaction_id: string | null;
  row_count: number;
  // Backend returns the DataTable's column list as ``[{name, type}]``,
  // matching ``DataTable.columns`` shape — not a flat string array.
  columns: { name: string; type?: string }[];
}

export async function createSpreadsheetWorkspace(
  body: CreateSpreadsheetWorkspaceBody,
  folderId?: string,
): Promise<SpreadsheetWorkspace> {
  return apiFetch<SpreadsheetWorkspace>(`/spreadsheet-workspaces`, {
    method: "POST",
    body: JSON.stringify(body),
    headers: folderId ? { "X-Lodge-Library-Folder": folderId } : undefined,
  });
}

export async function listSpreadsheetWorkspaces(
  projectId: string,
  includeArchived = false,
  signal?: AbortSignal,
  sourceDocumentId?: string,
): Promise<SpreadsheetWorkspace[]> {
  const qs = new URLSearchParams({
    project_id: projectId,
    include_archived: String(includeArchived),
  });
  if (sourceDocumentId) qs.set("source_document_id", sourceDocumentId);
  return apiFetch<SpreadsheetWorkspace[]>(
    `/spreadsheet-workspaces?${qs.toString()}`,
    { signal },
  );
}

export async function getSpreadsheetWorkspace(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<SpreadsheetWorkspace> {
  return apiFetch<SpreadsheetWorkspace>(
    `/spreadsheet-workspaces/${workspaceId}`,
    { signal },
  );
}

export async function updateSpreadsheetWorkspace(
  workspaceId: string,
  body: UpdateSpreadsheetWorkspaceBody,
): Promise<SpreadsheetWorkspace> {
  return apiFetch<SpreadsheetWorkspace>(
    `/spreadsheet-workspaces/${workspaceId}`,
    {
      method: "PATCH",
      body: JSON.stringify(body),
    },
  );
}

export async function materializeSpreadsheetWorkspace(
  workspaceId: string,
  stateJson?: Record<string, unknown>,
): Promise<MaterializeResponse> {
  return apiFetch<MaterializeResponse>(
    `/spreadsheet-workspaces/${workspaceId}/materialize`,
    {
      method: "POST",
      body:
        stateJson === undefined
          ? undefined
          : JSON.stringify({ state_json: stateJson }),
    },
  );
}

/** Re-run the bound-DataTable seed and overwrite ``state_json``.
 *
 * Returns the updated workspace with fresh ``state_json``. The
 * caller should reload the Univer workbook from the new state.
 *
 * Destructive — any in-workbook edits are lost. Surfaces 502 when
 * object storage / parquet IO fails so the caller can show a real
 * error instead of falling through to a silent empty state. */
export async function reseedSpreadsheetWorkspace(
  workspaceId: string,
): Promise<SpreadsheetWorkspace> {
  return apiFetch<SpreadsheetWorkspace>(
    `/spreadsheet-workspaces/${workspaceId}/reseed`,
    { method: "POST" },
  );
}
