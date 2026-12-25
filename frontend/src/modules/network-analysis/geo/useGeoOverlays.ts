/**
 * The overlays this project can show: the deployment's (with their current
 * frames) and the project's own published images.
 *
 * Fetched once per project when the pane is geographic, and re-read on a
 * timer while any overlay is on: a radar index rolls every ten minutes, and
 * a live pane that never refreshed it would show the same frame all day.
 */
import { useEffect, useState } from "react";
import { fetchGeoOverlays, type GeoOverlay } from "./geoOverlays";

const REFRESH_MS = 120_000;

export interface UseGeoOverlaysArgs {
  projectId: string;
  enabled: boolean;
  /** Whether any overlay is switched on; drives the refresh timer. */
  live: boolean;
}

export function useGeoOverlays({ projectId, enabled, live }: UseGeoOverlaysArgs): GeoOverlay[] {
  const [catalogue, setCatalogue] = useState<GeoOverlay[]>([]);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | null = null;
    const load = async () => {
      try {
        setCatalogue(await fetchGeoOverlays(projectId, controller.signal));
      } catch {
        // A catalogue that could not be read leaves the last answer standing.
      }
      if (live && !controller.signal.aborted) timer = setTimeout(load, REFRESH_MS);
    };
    void load();
    return () => {
      controller.abort();
      if (timer) clearTimeout(timer);
    };
  }, [enabled, live, projectId]);
  return catalogue;
}
