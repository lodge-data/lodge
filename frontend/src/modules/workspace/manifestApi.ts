/**
 * Wire types + fetcher for the backend module manifests.
 *
 * The backend exposes ``/api/manifest/assets`` and
 * ``/api/manifest/workspaces`` (see backend/api/manifest.py). These types
 * mirror the JSON shape; ``ManifestProvider`` fetches both when a
 * manifest-backed surface mounts and consumers read them through
 * ``useAssetManifest`` / ``useWorkspaceManifest`` hooks.
 *
 * Adding a new asset kind or workspace type backend-side automatically
 * shows up in the manifest payload without a frontend edit. Frontend
 * still owns the visual mapping (icon component, Tailwind badge class)
 * keyed by the manifest's ``icon`` / ``badge_color`` strings — that
 * lives in ``iconRegistry.ts`` / ``badgeRegistry.ts``.
 */

import { apiFetch } from "../../api/client";

export interface AssetManifestEntry {
  kind: string;
  table_name: string;
  display_name: string;
  display_plural: string;
  icon: string;
  is_project_scoped: boolean;
  route_template: string;
  creatable: boolean;
  gallery_visible: boolean;
  is_workspace: boolean;
}

export interface WorkspaceManifestEntry extends AssetManifestEntry {
  workspace_kind: string;
  workspace_type: string;
  capability_label: string | null;
  hub_page_key: string;
  badge_color: string;
  chat_seedable: boolean;
  consumed_asset_kinds: string[];
  produced_asset_kinds: string[];
  mutating: boolean;
  materialization_targets: WorkspaceMaterializationTarget[];
}

export interface WorkspaceMaterializationTarget {
  asset_kind: string;
  modes: string[];
  default_mode: string;
  label: string;
  description: string | null;
  registry_materializer: boolean;
}

export interface AssetManifestResponse {
  assets: AssetManifestEntry[];
}

export interface WorkspaceManifestResponse {
  workspaces: WorkspaceManifestEntry[];
}

export async function fetchAssetManifest(
  signal?: AbortSignal,
): Promise<AssetManifestResponse> {
  return apiFetch<AssetManifestResponse>("/manifest/assets", { signal });
}

export async function fetchWorkspaceManifest(
  signal?: AbortSignal,
): Promise<WorkspaceManifestResponse> {
  return apiFetch<WorkspaceManifestResponse>("/manifest/workspaces", {
    signal,
  });
}
