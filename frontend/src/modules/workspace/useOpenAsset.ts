import { getWorkspaceOpenPath } from "@/hooks/workspaceRegistry";
import { listLinkedConversations } from "@/modules/workspace-hub/api";
import { useCallback, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { getAssetKindMeta } from "./assetKindMeta";
import type { AssetKind } from "./api";

/** Minimum shape every caller needs to open an asset.
 *
 * Both ``AssetDescriptor`` (project workspace gallery) and
 * ``AssetSearchHit`` (Cmd-K palette / entity search) happen to carry
 * these three fields. Accepting the intersection lets both surfaces
 * route through the same hook without a wrapper adapter. */
export interface OpenableAsset {
  kind: AssetKind;
  id: string;
  project_id: string | null;
}

/**
 * Where opening an asset goes. Like opening a file in Drive, this shows the
 * thing itself: a workspace in its tabbed surface, and a table, document,
 * video or file in the surface that edits or plays it (finding or creating
 * its workspace the first time). The info page is only the destination for
 * kinds with nothing else to show; elsewhere it is an explicit choice
 * (``assetInfoPath``).
 */
export function assetOpenPath(
  kind: string,
  projectId: string,
  id: string,
): string {
  const meta = getAssetKindMeta(kind);
  if (meta.chatKind) return getWorkspaceOpenPath(meta.chatKind, projectId, id);
  return meta.locationPath?.(projectId, id) ?? meta.detailPath(projectId, id);
}

/** The asset's info page: details, lineage, history and settings. */
export function assetInfoPath(
  kind: string,
  projectId: string,
  id: string,
): string {
  return getAssetKindMeta(kind).detailPath(projectId, id);
}

/** Whether opening and the info page are different destinations. */
export function hasSeparateInfo(kind: string): boolean {
  const meta = getAssetKindMeta(kind);
  return Boolean(meta.chatKind || meta.locationPath);
}

/** Open assets as themselves; keep their info page an explicit choice.
 *
 * A workspace reopens in the most recent chat that already has it open (its
 * transcript and pane state come back with it), or a fresh chat otherwise;
 * one bounded lookup at click time. A new tab opens synchronously, because a
 * browser blocks a tab opened after an await. */
export function useOpenAsset() {
  const navigate = useNavigate();
  const sequence = useRef(0);
  const openAssetInfo = useCallback(
    (asset: OpenableAsset) => {
      if (!asset.project_id) return;
      navigate(assetInfoPath(asset.kind, asset.project_id, asset.id));
    },
    [navigate],
  );
  const openAsset = useCallback(
    async (asset: OpenableAsset, options: { newTab?: boolean } = {}) => {
      const projectId = asset.project_id;
      if (!projectId) return;
      const path = assetOpenPath(asset.kind, projectId, asset.id);
      if (options.newTab) {
        window.open(path, "_blank", "noopener,noreferrer");
        return;
      }
      const current = ++sequence.current;
      if (asset.kind === "app_workspace" || !getAssetKindMeta(asset.kind).chatKind) {
        navigate(path);
        return;
      }
      try {
        const linked = await listLinkedConversations(projectId, asset.id);
        // Two quick clicks race; only the last click's answer may steer.
        if (current !== sequence.current) return;
        // The API orders starred-first; resuming means the most RECENT, so a
        // months-old starred chat must not beat yesterday's working one.
        const latest = [...linked].sort((a, b) =>
          (b.last_message_at ?? b.updated_at).localeCompare(
            a.last_message_at ?? a.updated_at,
          ),
        )[0];
        navigate(
          latest
            ? `${path}&conversation=${encodeURIComponent(latest.id)}&agent=closed`
            : path,
        );
      } catch {
        if (current === sequence.current) navigate(path);
      }
    },
    [navigate],
  );
  return { openAsset, openAssetInfo };
}
