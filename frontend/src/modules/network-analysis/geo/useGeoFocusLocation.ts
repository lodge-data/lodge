import { useEffect, useRef, type RefObject } from "react";
import type { Map as MapLibreMap } from "maplibre-gl";
import type { GeoFocusLocation } from "./useGeoSearchFocus";

type FocusMap = Pick<MapLibreMap, "jumpTo" | "getZoom" | "getPitch" | "getBearing">;

/** Focus once at the destination, without fetching intermediate map tiles. */
export function useGeoFocusLocation(
  mapRef: RefObject<FocusMap | null>,
  focusLocation: GeoFocusLocation | null | undefined,
  mapReadyToken: number,
) {
  const consumedToken = useRef<number | null>(null);
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !focusLocation || consumedToken.current === focusLocation.token) return;
    // A recreated map must not replay an older focus after the operator moved.
    consumedToken.current = focusLocation.token;
    map.jumpTo({
      center: [focusLocation.longitude, focusLocation.latitude],
      zoom: focusLocation.zoom ?? Math.max(map.getZoom(), 14),
      pitch: focusLocation.pitch ?? map.getPitch(),
      bearing: focusLocation.bearing ?? map.getBearing(),
    });
  }, [mapRef, focusLocation, mapReadyToken]);
}
