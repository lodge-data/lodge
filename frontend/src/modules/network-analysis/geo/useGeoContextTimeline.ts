import { useCallback } from "react";

import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import { geoNodeLngLat } from "./geoCoordinates";
import type { GeoFocusLocation } from "./useGeoSearchFocus";
import type { GeoImageryFrame } from "./geoImageryLayer";
import type { GeoTemporalSelection } from "./geoTemporal";
import type { GeoTimelineEvent } from "./geoTimelineEvents";
import { useGeoTimelineEvents } from "./useGeoTimelineEvents";

export function useGeoContextTimeline({
  projectId,
  entityId,
  temporal,
  imageryFrames,
  refreshToken,
  graph,
  onPlayhead,
  onSelectEntity,
  onFocus,
}: {
  projectId: string | null;
  entityId: string | null;
  temporal: GeoTemporalSelection;
  imageryFrames: readonly GeoImageryFrame[];
  refreshToken: number;
  graph: PackedNetworkBinaryGraph | null;
  onPlayhead: (epochSeconds: number) => void;
  onSelectEntity: (entityId: string) => void;
  onFocus: (location: GeoFocusLocation) => void;
}) {
  const result = useGeoTimelineEvents({
    projectId,
    entityId,
    temporal,
    imageryFrames,
    refreshToken,
  });
  const select = useCallback((event: GeoTimelineEvent) => {
    onPlayhead(event.epochSeconds);
    onSelectEntity(event.entityId);
    if (event.location) {
      onFocus({ ...event.location, token: Date.now() });
      return;
    }
    const index = graph?.coordinateSpace === "lnglat"
      ? graph.nodeIndexOf(event.entityId)
      : undefined;
    if (index === undefined || !graph) return;
    const [longitude, latitude] = geoNodeLngLat(graph, index);
    onFocus({ longitude, latitude, token: Date.now() });
  }, [graph, onFocus, onPlayhead, onSelectEntity]);
  return { ...result, select };
}
