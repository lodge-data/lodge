import { defineSourceText } from "@/lib/i18n";
import { useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import type { SpatialBeliefDetail } from "./spatialBeliefTypes";

interface BeliefState {
  requestKey: string;
  belief: SpatialBeliefDetail | null;
  error: string | null;
}

export function useSpatialBelief(
  modelId: string | null,
  entityId: string | null,
  playheadEpochSeconds: number,
  refreshToken: number,
) {
  const [state, setState] = useState<BeliefState | null>(null);
  const asOfSecond = Math.floor(playheadEpochSeconds);
  const requestKey =
    modelId && entityId
      ? `${modelId}:${entityId}:${asOfSecond}:${refreshToken}`
      : null;

  useEffect(() => {
    if (!modelId || !entityId || !requestKey) return;
    const controller = new AbortController();
    const params = new URLSearchParams({
      as_of_epoch_seconds: String(asOfSecond),
    });
    void apiFetch<SpatialBeliefDetail>(
      `/network/site-models/${encodeURIComponent(modelId)}/entities/${encodeURIComponent(entityId)}/spatial-belief?${params}`,
      { signal: controller.signal },
    )
      .then((belief) => setState({ requestKey, belief, error: null }))
      .catch((cause) => {
        if (controller.signal.aborted) return;
        setState({
          requestKey,
          belief: null,
          error:
            cause instanceof Error
              ? cause.message
              : defineSourceText("Could not load spatial evidence"),
        });
      });
    return () => controller.abort();
  }, [asOfSecond, entityId, modelId, requestKey]);

  const current = requestKey && state?.requestKey === requestKey ? state : null;
  return {
    belief: current?.belief ?? null,
    error: current?.error ?? null,
    loading: Boolean(requestKey && !current),
  };
}
