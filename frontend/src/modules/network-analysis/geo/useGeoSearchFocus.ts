import { useCallback, useEffect, useRef } from "react";
import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import { geoNodeLngLat } from "./geoCoordinates";
import type { SearchResult } from "../types";

export interface GeoFocusLocation {
  longitude: number;
  latitude: number;
  token: number;
  zoom?: number;
  pitch?: number;
  bearing?: number;
}

interface UseGeoSearchFocusArgs {
  enabled: boolean;
  graph: PackedNetworkBinaryGraph | null;
  onPick: (id: string, loadMode: "if-missing" | "never") => void;
  onFocus: (location: GeoFocusLocation) => void;
  results?: readonly SearchResult[];
  entityTypes?: readonly string[];
}

export function useGeoSearchFocus({
  enabled,
  graph,
  onPick,
  onFocus,
  results,
  entityTypes,
}: UseGeoSearchFocusArgs) {
  const pendingIdRef = useRef<string | null>(null);
  const focusTokenRef = useRef(0);

  const resolveFocus = useCallback(
    (id: string) => {
      if (!graph || graph.coordinateSpace !== "lnglat") return false;
      const index = graph.nodeIndexOf(id);
      if (index === undefined) return false;
      const [longitude, latitude] = geoNodeLngLat(graph, index);
      focusTokenRef.current += 1;
      onFocus({ longitude, latitude, token: focusTokenRef.current });
      return true;
    },
    [graph, onFocus],
  );

  const pickAndFocus = useCallback(
    (id: string) => {
      const type = results?.find((result) => result.id === id)?.entity_type;
      const excluded = Boolean(
        enabled && type && entityTypes?.length && !entityTypes.includes(type),
      );
      onPick(id, excluded ? "never" : "if-missing");
      if (excluded) {
        pendingIdRef.current = null;
        return;
      }
      if (!enabled) return;
      pendingIdRef.current = id;
      if (resolveFocus(id)) pendingIdRef.current = null;
    },
    [enabled, entityTypes, onPick, resolveFocus, results],
  );

  useEffect(() => {
    const id = pendingIdRef.current;
    if (!enabled || !id) return;
    if (resolveFocus(id)) pendingIdRef.current = null;
  }, [enabled, graph, resolveFocus]);

  return pickAndFocus;
}
