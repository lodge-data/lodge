/**
 * Hooks for consuming the asset + workspace manifests provided by
 * ``ManifestProvider``. Split into a separate file so the provider
 * module exports only the component (Vite fast-refresh constraint).
 *
 * Returns ``null`` from ``useAssetEntry`` / ``useAssetMeta`` while the
 * manifest is still loading; consumers usually pair this with a
 * bundled static fallback during the brief load window.
 */

import { useContext, useMemo } from "react";
import type { TablerIcon } from "@tabler/icons-react";

import { ManifestContext } from "../../providers/ManifestProvider";
import type { AssetManifestEntry, WorkspaceManifestEntry } from "./manifestApi";
import { resolveBadgeClass } from "./badgeRegistry";
import { resolveIcon } from "./iconRegistry";

export function useAssetManifest(): {
  assets: AssetManifestEntry[] | null;
  isLoading: boolean;
  error: Error | null;
} {
  const { assets, isLoading, error } = useContext(ManifestContext);
  return { assets, isLoading, error };
}

export function useWorkspaceManifest(): {
  workspaces: WorkspaceManifestEntry[] | null;
  isLoading: boolean;
  error: Error | null;
} {
  const { workspaces, isLoading, error } = useContext(ManifestContext);
  return { workspaces, isLoading, error };
}

export function useAssetEntry(kind: string): AssetManifestEntry | null {
  const { assets } = useAssetManifest();
  return useMemo(() => {
    if (assets === null) return null;
    return assets.find((a) => a.kind === kind) ?? null;
  }, [assets, kind]);
}

export function useWorkspaceEntry(
  workspaceKind: string,
): WorkspaceManifestEntry | null {
  const { workspaces } = useWorkspaceManifest();
  return useMemo(() => {
    if (workspaces === null) return null;
    return workspaces.find((w) => w.workspace_kind === workspaceKind) ?? null;
  }, [workspaces, workspaceKind]);
}

export interface AssetMeta {
  Icon: TablerIcon;
  displayName: string;
  displayPlural: string;
  badgeClass: string;
  detailPath: (projectId: string, assetId: string) => string;
  chatKind: string | null;
  isWorkspace: boolean;
  creatable: boolean;
}

export function useAssetMeta(kind: string): AssetMeta | null {
  const entry = useAssetEntry(kind);
  const { workspaces } = useWorkspaceManifest();
  return useMemo(() => {
    if (entry === null) return null;
    const workspaceMatch =
      entry.is_workspace && workspaces
        ? (workspaces.find((w) => w.kind === entry.kind) ?? null)
        : null;
    return {
      Icon: resolveIcon(entry.icon),
      displayName: entry.display_name,
      displayPlural: entry.display_plural,
      badgeClass: resolveBadgeClass(entry.kind, workspaceMatch?.badge_color),
      detailPath: (projectId: string, assetId: string) =>
        entry.route_template
          .replace("{project_id}", projectId)
          .replace("{asset_id}", assetId),
      chatKind: workspaceMatch ? workspaceMatch.workspace_kind : null,
      isWorkspace: entry.is_workspace,
      creatable: entry.creatable,
    };
  }, [entry, workspaces]);
}
