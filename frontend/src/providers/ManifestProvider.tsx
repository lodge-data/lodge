/**
 * Fetches the asset + workspace manifests when a manifest-backed surface
 * mounts and exposes them via Context so consumers can replace hardcoded
 * per-kind maps with runtime lookups.
 *
 * The manifest is the backend's public-safe view of every registered
 * AssetModule / WorkspaceModule (see backend/api/manifest.py). Adding
 * a new workspace type backend-side automatically appears on the
 * frontend through the hooks in ``useManifest.ts`` — the only frontend
 * edit required is an icon entry in ``iconRegistry.ts`` (and only if
 * the backend names an icon the registry doesn't already know).
 *
 * Loading state: hooks return ``isLoading: true`` until both manifests
 * land. Consumers that render before the manifest is ready should
 * either wait or fall back to the bundled static registry data — this provider
 * does not block render to keep the initial paint fast.
 */

import { createContext, useEffect, useState, type ReactNode } from "react";

import {
  fetchAssetManifest,
  fetchWorkspaceManifest,
  type AssetManifestEntry,
  type WorkspaceManifestEntry,
} from "../modules/workspace/manifestApi";

export interface ManifestState {
  assets: AssetManifestEntry[] | null;
  workspaces: WorkspaceManifestEntry[] | null;
  isLoading: boolean;
  error: Error | null;
}

const INITIAL_STATE: ManifestState = {
  assets: null,
  workspaces: null,
  isLoading: true,
  error: null,
};

// eslint-disable-next-line react-refresh/only-export-components
export const ManifestContext = createContext<ManifestState>(INITIAL_STATE);

export function ManifestProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<ManifestState>(INITIAL_STATE);

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;
    Promise.all([
      fetchAssetManifest(controller.signal),
      fetchWorkspaceManifest(controller.signal),
    ])
      .then(([assetRes, workspaceRes]) => {
        if (cancelled) return;
        setState({
          assets: assetRes.assets,
          workspaces: workspaceRes.workspaces,
          isLoading: false,
          error: null,
        });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        // Manifest fetch should never permanently fail — the user is
        // already authenticated to reach the SPA, and the endpoint has
        // no per-tenant gating today. Surface the error in state so a
        // future error boundary can show a toast; consumers fall back
        // to bundled static maps in the meantime.
        setState((prev) => ({
          ...prev,
          isLoading: false,
          error: err instanceof Error ? err : new Error(String(err)),
        }));
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, []);

  return (
    <ManifestContext.Provider value={state}>
      {children}
    </ManifestContext.Provider>
  );
}
