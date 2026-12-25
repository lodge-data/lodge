import { apiFetch } from "@/api/client";
import type { AssetKind } from "@/modules/workspace/api";

function isNotFound(err: unknown): boolean {
  return (
    typeof err === "object" &&
    err !== null &&
    "status" in err &&
    (err as { status: unknown }).status === 404
  );
}

export interface AssetNoteRead {
  id: string;
  project_id: string;
  asset_kind: AssetKind;
  asset_id: string;
  body: string;
  version: number;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
}

export async function fetchAssetNote(
  projectId: string,
  kind: AssetKind,
  assetId: string,
): Promise<AssetNoteRead | null> {
  const qs = new URLSearchParams({
    asset_kind: kind,
    asset_id: assetId,
  }).toString();
  try {
    return await apiFetch<AssetNoteRead>(`/projects/${projectId}/notes?${qs}`);
  } catch (err) {
    // 404 = no note yet — a common case, not an error.
    if (isNotFound(err)) return null;
    throw err;
  }
}

export async function upsertAssetNote(
  projectId: string,
  kind: AssetKind,
  assetId: string,
  body: string,
  ifMatchVersion?: number,
): Promise<AssetNoteRead> {
  return apiFetch<AssetNoteRead>(`/projects/${projectId}/notes`, {
    method: "PUT",
    body: JSON.stringify({
      asset_kind: kind,
      asset_id: assetId,
      body,
      ...(ifMatchVersion !== undefined
        ? { if_match_version: ifMatchVersion }
        : {}),
    }),
  });
}

export async function deleteAssetNote(
  projectId: string,
  kind: AssetKind,
  assetId: string,
): Promise<void> {
  const qs = new URLSearchParams({
    asset_kind: kind,
    asset_id: assetId,
  }).toString();
  await apiFetch<void>(`/projects/${projectId}/notes?${qs}`, {
    method: "DELETE",
  });
}
