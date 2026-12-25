import { useCallback } from "react";

import type { GeoTemporalControllerState } from "../geo/useGeoTemporalController";
import {
  operationalMapInvalidationEpoch,
  useOperationalMapLive,
  type OperationalMapTopic,
} from "../geo/useOperationalMapLive";

export function useSpatialOperationalMapLive({
  projectId,
  enabled,
  temporal,
}: {
  projectId: string;
  enabled: boolean;
  temporal: Pick<GeoTemporalControllerState, "acceptLiveUpdate">;
}) {
  const onInvalidation = useCallback(
    (topics: ReadonlySet<OperationalMapTopic>, recordedAt: string) => {
      if (!topics.has("spatial")) return;
      temporal.acceptLiveUpdate(operationalMapInvalidationEpoch(recordedAt));
    },
    [temporal],
  );

  return useOperationalMapLive({
    projectId,
    enabled,
    onInvalidation,
    cursorScope: "spatial",
  });
}
