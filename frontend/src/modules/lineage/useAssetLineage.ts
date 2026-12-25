import { useEffect, useState } from "react";
import { useLatest } from "@/hooks/useLatest";
import type { AssetKind } from "@/modules/workspace/api";
import { fetchAssetLineage, fetchFullUpstream, type LineageResponse } from "./api";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export type LineageLoadState =
  | { status: "loading" }
  | { status: "ready"; upstream: LineageResponse; downstream: LineageResponse }
  | { status: "error"; message: LocalizedText };

/** Shared fetch hook for the lineage sidepanel + graph views.
 *
 * Fires two requests (upstream + downstream) because the BFS
 * ``direction=both`` response doesn't partition nodes by side, which
 * the graph layout needs. Upstream is always the full chain back to the
 * original sources: provenance never stops at a middle step, and copies
 * fold into one node so it stays readable. ``depth`` and the caps bound
 * the downstream side, which can fan out to every row a table produced. */
// The map view renders every returned downstream node; beyond this the
// layout is unreadable and the tab freezes long before the server's own cap.
const MAX_DOWNSTREAM_NODES = 150;
const MAX_DOWNSTREAM_EDGES = 450;

type SideLoad =
  | { key: string; status: "ready"; data: LineageResponse }
  | { key: string; status: "error"; message: LocalizedText };

function useLineageSide(key: string, read: () => Promise<LineageResponse>): SideLoad | null {
  const [load, setLoad] = useState<SideLoad | null>(null);
  const readRef = useLatest(read);
  useEffect(() => {
    let cancelled = false;
    readRef
      .current()
      .then((data) => {
        if (!cancelled) setLoad({ key, status: "ready", data });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setLoad({
          key,
          status: "error",
          message: err instanceof Error ? err.message : defineText("Failed to load lineage"),
        });
      });
    return () => {
      cancelled = true;
    };
  }, [key, readRef]);
  // A load for an earlier key is still loading for this one.
  return load?.key === key ? load : null;
}

export function useAssetLineage(
  assetKind: AssetKind,
  assetId: string,
  depth: number,
): LineageLoadState {
  // Upstream is the full chain whatever the hop count, so a hop change
  // re-reads only the downstream side.
  const upstream = useLineageSide(`${assetKind}:${assetId}`, () =>
    fetchFullUpstream(assetKind, assetId),
  );
  const downstream = useLineageSide(`${assetKind}:${assetId}:${depth}`, () =>
    fetchAssetLineage(assetKind, assetId, {
      direction: "downstream",
      depth,
      maxNodes: MAX_DOWNSTREAM_NODES,
      maxEdges: MAX_DOWNSTREAM_EDGES,
      maxMs: 1000,
    }),
  );
  if (upstream?.status === "error") return { status: "error", message: upstream.message };
  if (downstream?.status === "error") return { status: "error", message: downstream.message };
  if (upstream?.status === "ready" && downstream?.status === "ready") {
    return { status: "ready", upstream: upstream.data, downstream: downstream.data };
  }
  return { status: "loading" };
}
