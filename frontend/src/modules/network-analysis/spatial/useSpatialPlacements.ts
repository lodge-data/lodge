import { defineSourceText } from "@/lib/i18n";
import { useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import type { SpatialEntityPlacement } from "./spatialPlacements";

interface PlacementResponse {
  placements?: SpatialEntityPlacement[];
}

interface PlacementState {
  requestKey: string;
  placements: SpatialEntityPlacement[];
  error: string | null;
}

export function useSpatialPlacements(
  modelId: string | null,
  playheadEpochSeconds: number,
  refreshToken: number,
) {
  const [state, setState] = useState<PlacementState | null>(null);
  const asOfSecond = Math.floor(playheadEpochSeconds);
  const requestKey = modelId
    ? `${modelId}:${asOfSecond}:${refreshToken}`
    : null;

  useEffect(() => {
    if (!modelId || !requestKey) return;
    const controller = new AbortController();
    const params = new URLSearchParams({
      as_of_epoch_seconds: String(asOfSecond),
    });
    void apiFetch<PlacementResponse>(
      `/network/site-models/${encodeURIComponent(modelId)}/placements?${params}`,
      { signal: controller.signal },
    )
      .then((response) => {
        setState({
          requestKey,
          placements: response.placements ?? [],
          error: null,
        });
      })
      .catch((cause) => {
        if (!controller.signal.aborted) {
          setState({
            requestKey,
            placements: [],
            error:
              cause instanceof Error
                ? cause.message
                : defineSourceText("Could not load spatial objects"),
          });
        }
      });
    return () => controller.abort();
  }, [asOfSecond, modelId, refreshToken, requestKey]);

  const current = requestKey && state?.requestKey === requestKey ? state : null;
  return {
    placements: current?.placements ?? [],
    error: current?.error ?? null,
    loading: Boolean(requestKey && !current),
  };
}
