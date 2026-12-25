/** How a time-series property is summarized into the single value shown on the entity. */
export const TIME_SERIES_SHADOWS = [
  "latest",
  "first",
  "mean",
  "sum",
  "min",
  "max",
  "count",
] as const;
export type TimeSeriesShadow = (typeof TIME_SERIES_SHADOWS)[number];
/** Reductions that only make sense over numbers; the validator rejects them elsewhere. */
export const NUMERIC_TIME_SERIES_SHADOWS: readonly TimeSeriesShadow[] = [
  "mean",
  "sum",
  "min",
  "max",
];
