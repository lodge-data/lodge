import type { MapViewState } from "@deck.gl/core";
import { useEffect, useState } from "react";

export function usePersistedGeoCamera(
  defaultCamera: MapViewState,
  initialCamera: Partial<MapViewState> | null | undefined,
  onCameraChange: ((camera: MapViewState) => void) | undefined,
) {
  const [camera, setCamera] = useState<MapViewState>(() => ({
    ...defaultCamera,
    ...initialCamera,
  }));
  useEffect(() => {
    if (!onCameraChange) return;
    const timer = window.setTimeout(() => onCameraChange(camera), 200);
    return () => window.clearTimeout(timer);
  }, [camera, onCameraChange]);
  useEffect(() => {
    if (!initialCamera) return;
    const timer = window.setTimeout(
      () => setCamera((current) => ({ ...current, ...initialCamera })),
      0,
    );
    return () => window.clearTimeout(timer);
  }, [initialCamera]);
  return [camera, setCamera] as const;
}
