import { useCallback, useEffect, useRef, useState } from "react";

import { apiFetch } from "@/api/client";
import type { SpatialEntityPlacement } from "./spatialPlacements";
import { defineSourceText, defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

interface SnapshotPlacementResponse {
  snapshot: {
    id: string;
    site_model_id: string;
    source_operation_run_id: string | null;
    label: string | null;
    captured_at: string;
    content_hash: string;
  };
  placements: SpatialEntityPlacement[];
}

export interface SpatialComparisonBaseline {
  epochSeconds: number;
  placements: SpatialEntityPlacement[];
  label: LocalizedText | null;
  contentHash: string | null;
  siteModelId: string | null;
}

export async function fetchSpatialSnapshotBaseline(
  snapshotId: string,
  signal?: AbortSignal,
): Promise<SpatialComparisonBaseline> {
  const response = await apiFetch<SnapshotPlacementResponse>(
    `/network/spatial-world-snapshots/${encodeURIComponent(snapshotId)}/placements`,
    { signal },
  );
  const epochSeconds = Date.parse(response.snapshot.captured_at) / 1000;
  if (!Number.isFinite(epochSeconds)) {
    throw new Error(
      defineSourceText("The operation input has an invalid capture time"),
    );
  }
  return {
    epochSeconds,
    placements: response.placements,
    label: response.snapshot.label ?? defineText("Verified operation input"),
    contentHash: response.snapshot.content_hash,
    siteModelId: response.snapshot.site_model_id,
  };
}

export function useSpatialComparisonBaseline() {
  const [baseline, setBaseline] = useState<SpatialComparisonBaseline | null>(
    null,
  );
  const request = useRef<AbortController | null>(null);

  useEffect(() => () => request.current?.abort(), []);

  const clear = useCallback(() => {
    request.current?.abort();
    request.current = null;
    setBaseline(null);
  }, []);

  const pinTimeline = useCallback(
    (epochSeconds: number, placements: readonly SpatialEntityPlacement[]) => {
      request.current?.abort();
      request.current = null;
      setBaseline({
        epochSeconds,
        placements: [...placements],
        label: null,
        contentHash: null,
        siteModelId: null,
      });
    },
    [],
  );

  const pinSnapshot = useCallback(async (snapshotId: string) => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setBaseline(null);
    try {
      const next = await fetchSpatialSnapshotBaseline(
        snapshotId,
        controller.signal,
      );
      if (!controller.signal.aborted) setBaseline(next);
      return next;
    } finally {
      if (request.current === controller) request.current = null;
    }
  }, []);

  return { baseline, clear, pinTimeline, pinSnapshot };
}
