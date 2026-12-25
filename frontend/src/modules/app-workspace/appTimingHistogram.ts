/**
 * Upper bounds, in milliseconds, of the latency histogram buckets; the final
 * bucket holds everything above the last bound. The server defines the same
 * list (backend runtime_timings.py) and a test pins the two together, because
 * histograms from the two sides are only addable when the buckets agree.
 */
export const HISTOGRAM_BOUNDS_MS = [
  5, 10, 20, 40, 80, 160, 320, 640, 1280, 2560, 5120, 10240, 20480, 40960,
];
export const HISTOGRAM_LEN = HISTOGRAM_BOUNDS_MS.length + 1;

/** The longest duration a report may carry: a day, which no request reaches. */
export const MAX_DURATION_MS = 24 * 60 * 60 * 1000;

export function emptyHistogram(): number[] {
  return new Array<number>(HISTOGRAM_LEN).fill(0);
}

export function histogramIndex(ms: number): number {
  const index = HISTOGRAM_BOUNDS_MS.findIndex((bound) => ms <= bound);
  return index === -1 ? HISTOGRAM_BOUNDS_MS.length : index;
}

/** A measured duration as the whole milliseconds a report carries, or null
 *  when it is not a usable measurement (NaN, negative, absurdly large). */
export function wholeMilliseconds(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) {
    return null;
  }
  return Math.min(Math.round(value), MAX_DURATION_MS);
}
