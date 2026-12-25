import { useCallback } from "react";

import type { GeoTemporalControllerState } from "./useGeoTemporalController";
import {
  operationalMapInvalidationEpoch,
  useOperationalMapLive,
  type OperationalMapTopic,
} from "./useOperationalMapLive";

interface UseGeoOperationalMapLiveArgs {
  projectId: string;
  enabled: boolean;
  temporal: Pick<GeoTemporalControllerState, "acceptLiveUpdate">;
  refreshObjects: () => unknown;
  refreshIncidents: () => unknown;
}

/** Apply durable map invalidations without pulling while replay is scrubbed. */
export function useGeoOperationalMapLive({
  projectId,
  enabled,
  temporal,
  refreshObjects,
  refreshIncidents,
}: UseGeoOperationalMapLiveArgs) {
  const onInvalidation = useCallback(
    (topics: ReadonlySet<OperationalMapTopic>, recordedAt: string) => {
      // A workspace save is view state (camera, selection, filters), not map
      // data. Every pan and click saves it, so treating it as a live tick
      // re-read every layer and blanked the shapes after each gesture.
      if (![...topics].some((topic) => topic !== "workspace")) return;
      const accepted = temporal.acceptLiveUpdate(
        operationalMapInvalidationEpoch(recordedAt),
      );
      if (!accepted) return;
      if (topics.has("objects")) refreshObjects();
      if (topics.has("incidents")) refreshIncidents();
    },
    [refreshIncidents, refreshObjects, temporal],
  );

  return useOperationalMapLive({ projectId, enabled, onInvalidation });
}
