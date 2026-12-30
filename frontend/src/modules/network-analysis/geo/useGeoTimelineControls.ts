import { useCallback, useState } from "react";
import { rateForWindow, GEO_TEMPORAL_MIN_WINDOW_SECONDS } from "./geoTemporal";
import { recordedTimeDomain, type RecordedTimeDomain } from "./geoRecordedTime";
import type { GeoTemporalControllerState } from "./useGeoTemporalController";

/** The map's overview uses recorded dates; choosing a time owns the shared clock. */
export function useGeoTimelineControls(
  projectId: string | null,
  controller: GeoTemporalControllerState,
  allTime: boolean,
  setAllTime: (active: boolean) => void,
  relationshipDomain: RecordedTimeDomain | null,
) {
  const [tracks, setTracks] = useState<{
    projectId: string | null;
    domain: RecordedTimeDomain | null;
  } | null>(null);
  const onRecordedTimeDomain = useCallback((domain: RecordedTimeDomain | null) => {
    setTracks({ projectId, domain });
  }, [projectId]);
  const domain = recordedTimeDomain([
    ...(relationshipDomain ?? []),
    ...(tracks?.projectId === projectId ? tracks.domain ?? [] : []),
  ]);
  const overview = allTime && !controller.simulation && domain !== null;
  const selection = overview ? {
    startEpochSeconds: domain[0],
    endEpochSeconds: domain[1],
    playheadEpochSeconds: domain[1],
    rate: rateForWindow(domain[1] - domain[0]),
  } : controller.selection;

  // Deriving the overview must not persist an edit, refetch the map on every
  // arriving history chunk, or interrupt a replay/custom window. Transfer the
  // displayed span to the query clock only when the operator leaves overview.
  const chooseTime = () => {
    if (overview) {
      const start = Math.floor(domain[0]);
      const end = Math.max(Math.ceil(domain[1]), start + GEO_TEMPORAL_MIN_WINDOW_SECONDS);
      if (!controller.setCustomWindow(start, end)) return false;
    }
    setAllTime(false);
    return true;
  };
  const controls: GeoTemporalControllerState = {
    ...controller,
    selection,
    setPlayhead: (value) => {
      if (chooseTime()) controller.setPlayhead(value);
    },
    togglePlayback: () => {
      if (chooseTime()) controller.togglePlayback();
    },
    restart: () => {
      if (chooseTime()) controller.restart();
    },
    setRate: (rate) => {
      if (chooseTime()) controller.setRate(rate);
    },
    goLive: () => {
      setAllTime(false);
      controller.goLive();
    },
    selectRecentWindow: (duration) => {
      setAllTime(false);
      controller.selectRecentWindow(duration);
    },
    setCustomWindow: (start, end) => {
      const accepted = controller.setCustomWindow(start, end);
      if (accepted) setAllTime(false);
      return accepted;
    },
  };
  return {
    controls,
    hasRecordedTracks: tracks?.projectId === projectId && tracks.domain !== null,
    allTimeControl: {
      active: allTime,
      onChange: (active: boolean) => {
        if (active) setAllTime(true);
        else chooseTime();
      },
    },
    onRecordedTimeDomain,
  };
}
