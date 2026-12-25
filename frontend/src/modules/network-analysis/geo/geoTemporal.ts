/** Geographic replay state shared by the pane, track reader, and snapshot codec. */

export const GEO_TEMPORAL_MIN_WINDOW_SECONDS = 60;
// A century. The window was capped at a year when replay meant sensor data,
// but valid-time relationships (rosters, tenures, ownerships) span decades,
// and a cap below the data forces the scrubber to lie about the look-back.
export const GEO_TEMPORAL_MAX_WINDOW_SECONDS = 100 * 366 * 86_400;
export const GEO_TEMPORAL_DEFAULT_WINDOW_SECONDS = 30 * 86_400;

/** Data-clock seconds advanced for each real second of playback.
 *
 * Starts at real time because sensor data arrives at sensor speed. When the
 * slowest rate was 60x, a minute-wide window of camera observations replayed
 * in one second, which is not a replay a person can watch. Coarser rates still
 * exist for windows measured in days. */
export const GEO_TEMPORAL_RATES = [
  1, 10, 60, 600, 3_600, 21_600,
  // Valid-time windows span years, and the fastest sensor rate (six data
  // hours per real second) would replay a six-year roster history in two and
  // a half real hours. The coarse tail keeps any window's replay near the
  // sixty-second target.
  86_400, 604_800, 2_592_000, 7_884_000,
] as const;
export type GeoTemporalRate = (typeof GEO_TEMPORAL_RATES)[number];

export interface GeoTemporalSelection {
  startEpochSeconds: number;
  endEpochSeconds: number;
  playheadEpochSeconds: number;
  rate: GeoTemporalRate;
}

/**
 * View-neutral clock read by every physical or relational projection.
 *
 * The geographic names remain exported below because persisted workspaces and
 * existing map adapters use them, but the clock itself is not geographic.
 * A projection adapter decides what the selected instant means for its data.
 */
export type WorldTimeRate = GeoTemporalRate;
export type WorldTimeSelection = GeoTemporalSelection;

/**
 * Real seconds a full replay should take. The rate is picked so a window of
 * any width finishes in roughly this long: short windows play close to real
 * time, month-wide windows compress.
 */
const TARGET_REPLAY_SECONDS = 60;

/**
 * The gentlest rate that still replays the window in a watchable time.
 *
 * Indexing a fixed rate would mean either a month replaying in real time or a
 * minute flashing past in one second, depending on which end the constant was
 * tuned for.
 */
export function rateForWindow(durationSeconds: number): GeoTemporalRate {
  const needed = durationSeconds / TARGET_REPLAY_SECONDS;
  for (const rate of GEO_TEMPORAL_RATES) {
    if (rate >= needed) return rate;
  }
  return GEO_TEMPORAL_RATES[GEO_TEMPORAL_RATES.length - 1];
}

function wholeEpochSecond(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isSafeInteger(value)) return null;
  const date = new Date(value * 1_000);
  return Number.isFinite(date.getTime()) ? value : null;
}

function isGeoTemporalRate(value: unknown): value is GeoTemporalRate {
  return GEO_TEMPORAL_RATES.some((rate) => rate === value);
}

/**
 * Decode persisted or agent-supplied replay state without widening the query.
 * A malformed value is rejected as a whole: silently repairing one bound could
 * turn a saved seven-day question into a different interval.
 */
export function parseGeoTemporalSelection(
  value: unknown,
): GeoTemporalSelection | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const record = value as Record<string, unknown>;
  const startEpochSeconds = wholeEpochSecond(record.start_epoch_seconds);
  const endEpochSeconds = wholeEpochSecond(record.end_epoch_seconds);
  const playheadEpochSeconds = wholeEpochSecond(record.playhead_epoch_seconds);
  const rate = record.rate;
  if (
    startEpochSeconds === null ||
    endEpochSeconds === null ||
    playheadEpochSeconds === null ||
    !isGeoTemporalRate(rate)
  ) {
    return null;
  }
  const duration = endEpochSeconds - startEpochSeconds;
  if (
    duration < GEO_TEMPORAL_MIN_WINDOW_SECONDS ||
    duration > GEO_TEMPORAL_MAX_WINDOW_SECONDS ||
    playheadEpochSeconds < startEpochSeconds ||
    playheadEpochSeconds > endEpochSeconds
  ) {
    return null;
  }
  return { startEpochSeconds, endEpochSeconds, playheadEpochSeconds, rate };
}

export function serialiseGeoTemporalSelection(
  selection: GeoTemporalSelection,
): Record<string, number> {
  return {
    start_epoch_seconds: Math.round(selection.startEpochSeconds),
    end_epoch_seconds: Math.round(selection.endEpochSeconds),
    playhead_epoch_seconds: Math.round(selection.playheadEpochSeconds),
    rate: selection.rate,
  };
}

export function createDefaultGeoTemporalSelection(
  nowEpochSeconds = Math.floor(Date.now() / 1_000),
): GeoTemporalSelection {
  return {
    startEpochSeconds: nowEpochSeconds - GEO_TEMPORAL_DEFAULT_WINDOW_SECONDS,
    endEpochSeconds: nowEpochSeconds,
    playheadEpochSeconds: nowEpochSeconds,
    rate: rateForWindow(GEO_TEMPORAL_DEFAULT_WINDOW_SECONDS),
  };
}

export function selectionForRecentWindow(
  current: GeoTemporalSelection,
  durationSeconds: number,
  nowEpochSeconds = Math.floor(Date.now() / 1_000),
): GeoTemporalSelection | null {
  if (
    !Number.isSafeInteger(durationSeconds) ||
    durationSeconds < GEO_TEMPORAL_MIN_WINDOW_SECONDS ||
    durationSeconds > GEO_TEMPORAL_MAX_WINDOW_SECONDS
  ) {
    return null;
  }
  return {
    startEpochSeconds: nowEpochSeconds - durationSeconds,
    endEpochSeconds: nowEpochSeconds,
    playheadEpochSeconds: nowEpochSeconds,
    // Narrowing to a minute and keeping a six-hour-per-second rate would make
    // the new window unplayable, so the rate follows the window.
    rate: rateForWindow(durationSeconds),
  };
}

export function selectionForCustomWindow(
  startEpochSeconds: number,
  endEpochSeconds: number,
): GeoTemporalSelection | null {
  return parseGeoTemporalSelection({
    start_epoch_seconds: startEpochSeconds,
    end_epoch_seconds: endEpochSeconds,
    playhead_epoch_seconds: endEpochSeconds,
    // An explicit window is still a window: scale playback to it. A rejected
    // range never reaches here, so a negative duration cannot pick a rate.
    rate: rateForWindow(endEpochSeconds - startEpochSeconds),
  });
}

export function withGeoTemporalPlayhead(
  current: GeoTemporalSelection,
  playheadEpochSeconds: number,
): GeoTemporalSelection {
  return {
    ...current,
    playheadEpochSeconds: Math.min(
      current.endEpochSeconds,
      Math.max(current.startEpochSeconds, playheadEpochSeconds),
    ),
  };
}

/**
 * Move the shared clock to an instant, shifting its query window when another
 * projection selects a time outside the currently loaded interval.
 *
 * Relational valid-time may span decades while a sensor replay window spans
 * minutes. Clamping the former into the latter makes a shared clock fake the
 * requested year; shifting preserves the current window width and the exact
 * selected instant without widening the next physical-data query.
 */
export function selectionContainingPlayhead(
  current: GeoTemporalSelection,
  playheadEpochSeconds: number,
): GeoTemporalSelection {
  if (
    playheadEpochSeconds >= current.startEpochSeconds &&
    playheadEpochSeconds <= current.endEpochSeconds
  ) {
    return withGeoTemporalPlayhead(current, playheadEpochSeconds);
  }
  const duration = current.endEpochSeconds - current.startEpochSeconds;
  if (playheadEpochSeconds < current.startEpochSeconds) {
    return {
      ...current,
      startEpochSeconds: playheadEpochSeconds,
      endEpochSeconds: playheadEpochSeconds + duration,
      playheadEpochSeconds,
    };
  }
  return {
    ...current,
    startEpochSeconds: playheadEpochSeconds - duration,
    endEpochSeconds: playheadEpochSeconds,
    playheadEpochSeconds,
  };
}

export function advanceGeoTemporalSelection(
  current: GeoTemporalSelection,
  elapsedRealSeconds: number,
): GeoTemporalSelection {
  if (!Number.isFinite(elapsedRealSeconds) || elapsedRealSeconds <= 0) {
    return current;
  }
  return withGeoTemporalPlayhead(
    current,
    current.playheadEpochSeconds + elapsedRealSeconds * current.rate,
  );
}

export function geoTemporalAtEnd(selection: GeoTemporalSelection): boolean {
  return selection.playheadEpochSeconds >= selection.endEpochSeconds;
}

/** Fetch identity excludes the playhead so animation never repeats the read. */
export function geoTemporalWindowKey(selection: GeoTemporalSelection): string {
  return `${selection.startEpochSeconds}:${selection.endEpochSeconds}`;
}

/**
 * Every instant at which valid-time membership can change, sorted and
 * deduplicated, across every (from, to) array pair given. NaN encodes an
 * unbounded side. A ``validFrom`` changes
 * membership AT its value; a ``validTo`` is inclusive (the predicate admits
 * the bound itself), so its change instant is one second after it -- emitting
 * the bound itself would snap every later playhead back onto the last valid
 * second and draw expired relationships forever.
 */
export function validTimeBoundaries(
  validFrom: ArrayLike<number> | undefined,
  validTo: ArrayLike<number> | undefined,
  ...more: (ArrayLike<number> | undefined)[]
): number[] {
  const seen = new Set<number>();
  // Variadic because entities carry windows of their own alongside the
  // relationships': an alert that expires changes what the map shows even
  // when no edge starts or ends there, and a boundary set missing that
  // instant would snap the playhead past it and draw the alert forever.
  // Pairs, in order: (from, to), (from, to), ...
  const pairs: [
    ArrayLike<number> | undefined,
    ArrayLike<number> | undefined,
  ][] = [[validFrom, validTo]];
  for (let index = 0; index + 1 < more.length + 1; index += 2) {
    pairs.push([more[index], more[index + 1]]);
  }
  for (const [opens, closes] of pairs) {
    if (opens) {
      for (let index = 0; index < opens.length; index += 1) {
        const value = opens[index] ?? NaN;
        if (Number.isFinite(value)) seen.add(value);
      }
    }
    if (closes) {
      for (let index = 0; index < closes.length; index += 1) {
        const value = closes[index] ?? NaN;
        if (Number.isFinite(value)) seen.add(value + 1);
      }
    }
  }
  return [...seen].sort((a, b) => a - b);
}

/**
 * The playhead snapped to the last membership boundary at or before it.
 *
 * Between two boundaries the set of valid edges cannot change, so every
 * playhead in that span is the SAME question -- snapping makes them the same
 * value, and the scene downstream rebuilds only when the answer can differ,
 * not five times a second during playback. Before the first boundary nothing
 * timed is valid yet; one instant earlier than the first boundary states
 * that, stably. Null when nothing carries valid time: no boundaries means no
 * temporal question to ask of the scene at all.
 */
export function snapToValidTimeBoundary(
  boundaries: readonly number[],
  playheadEpochSeconds: number,
): number | null {
  if (boundaries.length === 0) return null;
  let low = 0;
  let high = boundaries.length - 1;
  if (playheadEpochSeconds < (boundaries[0] ?? 0)) {
    return (boundaries[0] ?? 0) - 1;
  }
  while (low < high) {
    const mid = Math.ceil((low + high) / 2);
    if ((boundaries[mid] ?? 0) <= playheadEpochSeconds) low = mid;
    else high = mid - 1;
  }
  return boundaries[low] ?? null;
}

/**
 * Whether a selection is indistinguishable from the untouched default: the
 * default width with the playhead resting at the end. Workspace persistence
 * saves the clock whether or not an operator ever touched it, so a saved
 * default-shaped window is a saved default, not a choice: it never claims the
 * clock and it opens at now.
 */
export function isDefaultShapedSelection(
  selection: GeoTemporalSelection,
): boolean {
  return (
    selection.endEpochSeconds - selection.startEpochSeconds ===
      GEO_TEMPORAL_DEFAULT_WINDOW_SECONDS &&
    selection.playheadEpochSeconds === selection.endEpochSeconds
    // Deliberately NOT the rate: the default window's rate is a derived
    // constant that has already changed once (the coarse-rate ladder moved
    // it from 6 hr/s to 1 day/s), and matching against the current value
    // re-locks every workspace saved under the previous one -- the exact
    // failure this predicate exists to end. The cost is small and honest:
    // an operator whose only gesture was a playback speed reads as
    // untouched, and one scrub reclaims the clock.
  );
}
