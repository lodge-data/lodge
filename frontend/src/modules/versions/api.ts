import { apiFetch } from "@/api/client";

/**
 * Asset kinds that expose snapshot version history. Matches the
 * per-kind recorders that expose asset_versions timeline endpoints.
 */
export type VersionedAssetKind =
  | "datatable"
  | "document"
  | "document_workspace"
  | "transform";

/**
 * Lightweight summary returned by list/page endpoints — omits the
 * full snapshot blob so a long history renders cheaply. Detail
 * endpoints return the full payload (see ``AssetVersionRead``).
 */
export interface AssetVersionSummary {
  id: string;
  asset_kind: string;
  asset_id: string;
  version_number: number;
  label: string | null;
  created_by: string | null;
  created_at: string;
}

/** Full snapshot row including the per-kind payload. */
export interface AssetVersionRead extends AssetVersionSummary {
  snapshot: Record<string, unknown>;
}

/**
 * Map a versioned-asset kind to its REST URL prefix. Kept here as
 * the single source of truth so a future kind rename only touches
 * one spot.
 */
function urlPrefix(kind: VersionedAssetKind, assetId: string): string {
  switch (kind) {
    case "datatable":
      return `/tables/${assetId}/versions`;
    case "document":
      return `/documents/${assetId}/versions`;
    case "document_workspace":
      return `/document-workspaces/${assetId}/versions`;
    case "transform":
      return `/transforms/${assetId}/versions`;
  }
}

export async function listVersions(
  kind: VersionedAssetKind,
  assetId: string,
  opts: { limit?: number; offset?: number } = {},
): Promise<AssetVersionSummary[]> {
  const params = new URLSearchParams();
  if (opts.limit !== undefined) params.set("limit", String(opts.limit));
  if (opts.offset !== undefined) params.set("offset", String(opts.offset));
  const qs = params.toString();
  const path = qs
    ? `${urlPrefix(kind, assetId)}?${qs}`
    : urlPrefix(kind, assetId);
  return apiFetch<AssetVersionSummary[]>(path);
}

export async function getVersion(
  kind: VersionedAssetKind,
  assetId: string,
  versionId: string,
): Promise<AssetVersionRead> {
  return apiFetch<AssetVersionRead>(`${urlPrefix(kind, assetId)}/${versionId}`);
}

export async function createVersion(
  kind: VersionedAssetKind,
  assetId: string,
  body: { label?: string | null } = {},
): Promise<AssetVersionSummary> {
  // Server accepts an empty JSON body; sending {} keeps the
  // request consistent regardless of label presence.
  return apiFetch<AssetVersionSummary>(urlPrefix(kind, assetId), {
    method: "POST",
    body: JSON.stringify(body.label ? { label: body.label } : {}),
  });
}

/**
 * Admin-gated: restore the asset's metadata fields from a past
 * snapshot. The server responds with the updated asset payload
 * (shape differs by kind). Callers don't read the body — they
 * refresh the version list afterwards to show the post-restore
 * snapshot the backend also writes.
 */
export async function restoreVersion(
  kind: VersionedAssetKind,
  assetId: string,
  versionId: string,
): Promise<unknown> {
  return apiFetch<unknown>(`${urlPrefix(kind, assetId)}/${versionId}/restore`, {
    method: "POST",
  });
}

// ---------------------------------------------------------------------------
// Diff
// ---------------------------------------------------------------------------

export interface ScalarChange {
  path: string;
  before: unknown;
  after: unknown;
}

export interface NamedListItem {
  name: string;
  before?: Record<string, unknown>;
  after?: Record<string, unknown>;
}

export interface NamedListDiff {
  path: string;
  added: NamedListItem[];
  removed: NamedListItem[];
  modified: NamedListItem[];
}

export interface OpaqueListChange {
  path: string;
  before_length: number;
  after_length: number;
}

export interface VersionDiffSummary {
  id: string;
  version_number: number;
  label: string | null;
}

export interface VersionDiffResponse {
  before: VersionDiffSummary;
  after: VersionDiffSummary;
  diff: {
    scalar_changes: ScalarChange[];
    named_list_diffs: NamedListDiff[];
    opaque_list_changes: OpaqueListChange[];
    unchanged: number;
  };
}

export async function diffVersions(
  kind: VersionedAssetKind,
  assetId: string,
  beforeId: string,
  afterId: string,
): Promise<VersionDiffResponse> {
  return apiFetch<VersionDiffResponse>(
    `${urlPrefix(kind, assetId)}/${beforeId}/diff/${afterId}`,
  );
}
