import { useEffect, useState } from "react";

import { apiFetch, ApiRequestError } from "@/api/client";
import { defineSourceText } from "@/lib/i18n";
import {
  parseSpatialCoverageProjection,
  type SpatialCoverageProjection,
} from "./spatialCoverage";

const DISPLAY_RESOLUTION_METRES = 0.1;

interface CoverageState {
  requestKey: string;
  projection: SpatialCoverageProjection | null;
  error: string | null;
}

export function useSpatialCoverageProjection(
  modelId: string | null,
  frameEntityId: string | null,
  playheadEpochSeconds: number,
  refreshToken: number,
) {
  const [state, setState] = useState<CoverageState | null>(null);
  const asOfSecond = Math.floor(playheadEpochSeconds);
  const requestKey =
    modelId && frameEntityId
      ? `${modelId}:${frameEntityId}:${asOfSecond}:${refreshToken}`
      : null;

  useEffect(() => {
    if (!modelId || !frameEntityId || !requestKey) return;
    const controller = new AbortController();
    void fetchSpatialCoverageProjection(
      modelId,
      frameEntityId,
      asOfSecond,
      controller.signal,
    )
      .then((response) => {
        setState({
          requestKey,
          projection: response,
          error: null,
        });
      })
      .catch((cause) => {
        if (controller.signal.aborted) return;
        setState({
          requestKey,
          projection: null,
          error:
            cause instanceof ApiRequestError && cause.status === 404
              ? null
              : cause instanceof Error
                ? cause.message
                : defineSourceText("Could not load the exploration map."),
        });
      });
    return () => controller.abort();
  }, [asOfSecond, frameEntityId, modelId, refreshToken, requestKey]);

  const current = requestKey && state?.requestKey === requestKey ? state : null;
  return {
    projection: current?.projection ?? null,
    error: current?.error ?? null,
    loading: Boolean(requestKey && !current),
  };
}

export async function fetchSpatialCoverageProjection(
  modelId: string,
  frameEntityId: string,
  observedBeforeEpochSeconds: number,
  signal?: AbortSignal,
): Promise<SpatialCoverageProjection> {
  const params = new URLSearchParams({
    frame_entity_id: frameEntityId,
    observed_before_epoch_seconds: String(observedBeforeEpochSeconds),
    resolution_m: String(DISPLAY_RESOLUTION_METRES),
  });
  const projection = parseSpatialCoverageProjection(
    await apiFetch<unknown>(
      `/network/site-models/${encodeURIComponent(modelId)}/coverage-projection?${params}`,
      { signal },
    ),
  );
  if (
    projection.site_model_id !== modelId ||
    projection.frame_entity_id !== frameEntityId
  ) {
    throw new Error(
      defineSourceText("The exploration map response is invalid."),
    );
  }
  return projection;
}
