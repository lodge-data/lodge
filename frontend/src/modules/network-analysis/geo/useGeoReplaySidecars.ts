import { useMemo } from "react";

import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import type { ColorSelection } from "../types";
import { buildObjectStateColors } from "./geoObjectStateColors";
import type { GeoObjectStateInput } from "./geoScene";
import type { GeoTemporalSelection } from "./geoTemporal";
import {
  geoAlertsThroughPlayhead,
  type UseGeoAlertsResult,
} from "./useGeoAlerts";
import {
  GEO_STATE_MAX_ENTITIES,
  useGeoObjectStates,
} from "./useGeoObjectStates";

const EMPTY_ENTITY_IDS: readonly string[] = [];

interface UseGeoReplaySidecarsArgs {
  projectId: string;
  graph: PackedNetworkBinaryGraph | null;
  colorSelection: ColorSelection;
  temporal: GeoTemporalSelection;
  alerts: UseGeoAlertsResult;
  liveRevision: number;
}

/** Time-aware incidents and object state that sit beside the cached artifact. */
export function useGeoReplaySidecars({
  projectId,
  graph,
  colorSelection,
  temporal,
  alerts,
  liveRevision,
}: UseGeoReplaySidecarsArgs) {
  const byState = colorSelection.kind === "object_state";
  const entityIds = useMemo(() => {
    if (!graph || !byState || graph.nodeCount > GEO_STATE_MAX_ENTITIES) {
      return EMPTY_ENTITY_IDS;
    }
    const ids = new Array<string>(graph.nodeCount);
    for (let index = 0; index < graph.nodeCount; index += 1) {
      ids[index] = graph.nodeIdAt(index);
    }
    return ids;
  }, [byState, graph]);

  const replayAlerts = useMemo(
    () => geoAlertsThroughPlayhead(alerts, temporal.playheadEpochSeconds),
    [alerts, temporal.playheadEpochSeconds],
  );
  const objectStateResult = useGeoObjectStates({
    projectId,
    entityIds,
    enabled: Boolean(graph) && byState,
    drawnCount: graph?.nodeCount ?? 0,
    temporal,
    refreshToken: liveRevision,
  });
  const objectStates = useMemo<GeoObjectStateInput | undefined>(
    () =>
      byState && objectStateResult.legend.length > 0
        ? {
            states: objectStateResult.states,
            colors: buildObjectStateColors(objectStateResult.legend),
          }
        : undefined,
    [byState, objectStateResult.legend, objectStateResult.states],
  );

  return { objectStateResult, objectStates, replayAlerts };
}
