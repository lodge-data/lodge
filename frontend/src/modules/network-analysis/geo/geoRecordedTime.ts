import type { GeoTrackScene } from "./geoTracks";

export type RecordedTimeDomain = readonly [number, number];

/** Only recorded bounds count. An open end is not a recording at today's date. */
export function recordedTimeDomain(
  values: Iterable<number | null | undefined>,
): RecordedTimeDomain | null {
  let first = Infinity;
  let last = -Infinity;
  for (const value of values) {
    if (value == null || !Number.isFinite(value) ||
        !Number.isFinite(new Date(value * 1_000).getTime())) continue;
    first = Math.min(first, value);
    last = Math.max(last, value);
  }
  return Number.isFinite(first) ? [first, last] : null;
}

/** Read the observations, never the request window or a proposed route. */
export function recordedTrackDomain(scene: GeoTrackScene | null): RecordedTimeDomain | null {
  if (!scene) return null;
  function* dates(recorded: GeoTrackScene) {
    for (const fix of recorded.fixes) yield fix.epochSeconds;
    for (const state of recorded.states ?? []) {
      yield state.epochSeconds;
      yield state.validUntilEpochSeconds;
    }
    for (const trail of recorded.trails) {
      if (trail.provenance === "observed") yield* trail.epochSeconds;
    }
  }
  return recordedTimeDomain(dates(scene));
}
