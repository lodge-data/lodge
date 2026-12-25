import Fuse, { type IFuseOptions } from "fuse.js";

/**
 * Forgiving fuzzy-search constructor used by sidebar filters and the
 * compact list filters. The threshold + ignoreLocation
 * calibration is shared so behavior feels consistent across UIs.
 */
export function createFuzzySearch<T>(
  items: T[],
  keys: IFuseOptions<T>["keys"],
): Fuse<T> {
  return new Fuse(items, {
    keys,
    threshold: 0.4,
    ignoreLocation: true,
  });
}
