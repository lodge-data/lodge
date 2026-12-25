import { useEffect, useMemo, useState } from "react";

import { getObjectLifecycle, type ObjectLifecycle } from "@/modules/operations/objectLifecycleApi";
import type { GeoImageryFrame } from "./geoImageryLayer";
import { geoTemporalWindowKey, type GeoTemporalSelection } from "./geoTemporal";
import { fetchGeoTracksWithGranularityFallback, type GeoTrackResponse } from "./geoTracksApi";
import {
  imageryTimelineEvents,
  lifecycleTimelineEvents,
  operationTimelineEvents,
  trackTimelineEvents,
  type GeoTimelineEvent,
} from "./geoTimelineEvents";

interface TimelineAnswer {
  key: string;
  lifecycle: ObjectLifecycle | null;
  tracks: GeoTrackResponse[];
  failed: boolean;
}

const EMPTY: GeoTimelineEvent[] = [];

export function useGeoTimelineEvents({
  projectId,
  entityId,
  temporal,
  imageryFrames,
  refreshToken,
}: {
  projectId: string | null;
  entityId: string | null;
  temporal: GeoTemporalSelection;
  imageryFrames: readonly GeoImageryFrame[];
  refreshToken: number;
}): {
  events: GeoTimelineEvent[];
  loading: boolean;
  failed: boolean;
  incomplete: boolean;
} {
  const windowKey = geoTemporalWindowKey(temporal);
  const key = projectId && entityId ? `${projectId}:${entityId}:${windowKey}:${refreshToken}` : "";
  const [answer, setAnswer] = useState<TimelineAnswer | null>(null);

  useEffect(() => {
    if (!projectId || !entityId) return;
    const controller = new AbortController();
    const start = new Date(temporal.startEpochSeconds * 1_000).toISOString();
    const end = new Date(temporal.endEpochSeconds * 1_000).toISOString();
    void Promise.allSettled([
      getObjectLifecycle(entityId, controller.signal, 200),
      fetchGeoTracksWithGranularityFallback({
        projectId,
        entityIds: [entityId],
        start,
        end,
        signal: controller.signal,
      }),
    ]).then(([lifecycle, tracks]) => {
      if (controller.signal.aborted) return;
      setAnswer({
        key,
        lifecycle: lifecycle.status === "fulfilled" ? lifecycle.value : null,
        tracks: tracks.status === "fulfilled" ? tracks.value.tracks : [],
        failed: lifecycle.status === "rejected" || tracks.status === "rejected",
      });
    });
    return () => controller.abort();
  }, [entityId, key, projectId, temporal.endEpochSeconds, temporal.startEpochSeconds]);

  const current = answer?.key === key ? answer : null;
  const events = useMemo(() => {
    if (!entityId) return EMPTY;
    return [
      ...lifecycleTimelineEvents(entityId, current?.lifecycle ?? null),
      ...trackTimelineEvents(entityId, current?.tracks ?? []),
      ...imageryTimelineEvents(entityId, imageryFrames),
      ...operationTimelineEvents(entityId, current?.lifecycle?.operation_history.events ?? []),
    ].sort((left, right) => left.epochSeconds - right.epochSeconds);
  }, [current, entityId, imageryFrames]);

  return {
    events,
    loading: Boolean(key) && answer?.key !== key,
    failed: current?.failed ?? false,
    incomplete: Boolean(
      current?.lifecycle?.history.has_more
      || current?.lifecycle?.operation_history.has_more,
    ),
  };
}
