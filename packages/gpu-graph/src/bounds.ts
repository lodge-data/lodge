/**
 * World-space bounds and the camera math that turns a view into them.
 *
 * Coordinates are the layout's own: the renderer draws raw layout x/y with an
 * identity transform, so the visible bounds ARE the bbox a data source is
 * asked for. Nothing has to be unscaled per window, which is what lets a
 * streamed window land exactly where the previous one left off.
 */

export interface ViewportBounds {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

export interface ViewportChange {
  bounds: ViewportBounds;
  zoom: number;
  localDetail: boolean;
}

/** Wait for the camera to rest this long before asking for a new window, so a
 *  drag does not fire one request per frame. */
export const VIEWPORT_REFETCH_DEBOUNCE_MS = 80;
export const VIEWPORT_EDGE_DETAIL_ZOOM_THRESHOLD = 1.5;

// A viewport is "similar enough" to skip a refetch when it hasn't zoomed or
// panned past this fraction. Stops the fitted overview (and sub-pixel jitter)
// from re-streaming what's already loaded.
const VIEWPORT_SIMILARITY_TOLERANCE = 0.15;

// Edge draw ceilings by zoom band. Far out, thousands of overlapping lines
// read as a grey wash, so only the highest-ranked edges are drawn.
const VERY_FAR_EDGE_LIMIT = 3_000;
const FAR_EDGE_LIMIT = 12_000;
const MID_EDGE_LIMIT = 60_000;

/**
 * True when two viewports show essentially the same region (zoom within ~15%
 * and pan within ~15% of width/height). Used to avoid re-streaming the loaded
 * window: only a real zoom-in or pan-to-new-area should refetch.
 */
/** Bounding box of the first ``count`` interleaved x, y pairs, or ``null``
 *  when there are none. */
export function boundsOfPositions(
  positions: ArrayLike<number>,
  count: number,
): ViewportBounds | null {
  if (count === 0) return null;
  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (let index = 0; index < count; index += 1) {
    const x = positions[index * 2];
    const y = positions[index * 2 + 1];
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (y < minY) minY = y;
    if (y > maxY) maxY = y;
  }
  return { minX, minY, maxX, maxY };
}

export function viewportBoundsSimilar(
  a: ViewportBounds,
  b: ViewportBounds,
): boolean {
  const aWidth = a.maxX - a.minX;
  const bWidth = b.maxX - b.minX;
  const aHeight = a.maxY - a.minY;
  const bHeight = b.maxY - b.minY;
  if (aWidth <= 0 || bWidth <= 0 || aHeight <= 0 || bHeight <= 0) return false;
  const sizeRatio = Math.max(
    aWidth / bWidth,
    bWidth / aWidth,
    aHeight / bHeight,
    bHeight / aHeight,
  );
  if (sizeRatio > 1 + VIEWPORT_SIMILARITY_TOLERANCE) return false;
  const aCenterX = (a.minX + a.maxX) / 2;
  const aCenterY = (a.minY + a.maxY) / 2;
  const bCenterX = (b.minX + b.maxX) / 2;
  const bCenterY = (b.minY + b.maxY) / 2;
  return (
    Math.abs(aCenterX - bCenterX) < bWidth * VIEWPORT_SIMILARITY_TOLERANCE &&
    Math.abs(aCenterY - bCenterY) < bHeight * VIEWPORT_SIMILARITY_TOLERANCE
  );
}

/**
 * Visible world bounds for a deck.gl OrthographicView. Drives viewport-streamed
 * windowing: the bounds are what a data source is asked to fill.
 */
export function viewportBoundsFromState(
  viewState: { target: readonly number[]; zoom: number },
  size: { width: number; height: number },
): ViewportBounds {
  const scale = Math.pow(2, viewState.zoom);
  const halfWidth = size.width / 2 / scale;
  const halfHeight = size.height / 2 / scale;
  const centerX = viewState.target[0] ?? 0;
  const centerY = viewState.target[1] ?? 0;
  return {
    minX: centerX - halfWidth,
    maxX: centerX + halfWidth,
    minY: centerY - halfHeight,
    maxY: centerY + halfHeight,
  };
}

/** How many edges to draw at a zoom, or ``null`` for all of them. */
export function gpuEdgeLodLimitForZoom(zoom: number): number | null {
  if (zoom < 5.5) return VERY_FAR_EDGE_LIMIT;
  if (zoom < 7) return FAR_EDGE_LIMIT;
  if (zoom < 8.5) return MID_EDGE_LIMIT;
  return null;
}
