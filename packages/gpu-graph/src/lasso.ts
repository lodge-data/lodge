// Lasso-selection geometry: freehand selection in screen space.
//
// A WebGL canvas and a 2D-canvas fallback can both drive lasso selection off
// this module, so they engage, snap and gate the selection identically.
// Everything here is a pure function of screen-space points, with no UI
// framework and no renderer state, so it is unit-testable in isolation and
// cannot drift between renderers.

export type ScreenPoint = [number, number];

// A gesture must span at least this many pixels before it counts as a lasso;
// smaller drags are treated as clicks and leave the current selection intact.
export const MIN_LASSO_SIZE_PX = 6;
// Minimum screen distance between recorded polygon vertices; keeps the point
// list bounded during a fast drag.
export const LASSO_POINT_SPACING_PX = 4;
// Nodes within this screen distance of the polygon (inside or hugging an edge)
// are included, so a slightly-loose loop still grabs the intended nodes.
export const LASSO_SNAP_PX = 12;
// Screen radius, added to a node's drawn radius, within which a pointerdown is
// treated as landing on that node (so a lasso/shift drag that starts on a node
// drags/clicks the node instead of drawing a lasso).
export const NODE_PICKING_RADIUS_PX = 8;

export function pointDistance(a: ScreenPoint, b: ScreenPoint): number {
  return Math.hypot(a[0] - b[0], a[1] - b[1]);
}

export function distanceToSegment(
  point: ScreenPoint,
  start: ScreenPoint,
  end: ScreenPoint,
): number {
  const dx = end[0] - start[0];
  const dy = end[1] - start[1];
  const lengthSquared = dx * dx + dy * dy;
  if (lengthSquared === 0) return pointDistance(point, start);
  const t = Math.max(
    0,
    Math.min(
      1,
      ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / lengthSquared,
    ),
  );
  return pointDistance(point, [start[0] + t * dx, start[1] + t * dy]);
}

export function distanceToPolyline(
  point: ScreenPoint,
  points: ScreenPoint[],
): number {
  if (points.length === 0) return Number.POSITIVE_INFINITY;
  if (points.length === 1) return pointDistance(point, points[0]);
  let min = Number.POSITIVE_INFINITY;
  for (let index = 1; index < points.length; index += 1) {
    min = Math.min(
      min,
      distanceToSegment(point, points[index - 1], points[index]),
    );
  }
  return min;
}

export function pointInPolygon(
  point: ScreenPoint,
  polygon: ScreenPoint[],
): boolean {
  if (polygon.length < 3) return false;
  let inside = false;
  for (
    let current = 0, previous = polygon.length - 1;
    current < polygon.length;
    previous = current++
  ) {
    const currentPoint = polygon[current];
    const previousPoint = polygon[previous];
    const crosses =
      currentPoint[1] > point[1] !== previousPoint[1] > point[1] &&
      point[0] <
        ((previousPoint[0] - currentPoint[0]) * (point[1] - currentPoint[1])) /
          (previousPoint[1] - currentPoint[1]) +
          currentPoint[0];
    if (crosses) inside = !inside;
  }
  return inside;
}

export function boundsOfScreenPoints(points: ScreenPoint[]): {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
} {
  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const point of points) {
    minX = Math.min(minX, point[0]);
    minY = Math.min(minY, point[1]);
    maxX = Math.max(maxX, point[0]);
    maxY = Math.max(maxY, point[1]);
  }
  return { minX, minY, maxX, maxY };
}

/** Longest side of the polygon's bounding box, in screen pixels. */
export function lassoSpanPx(polygon: ScreenPoint[]): number {
  if (polygon.length === 0) return 0;
  const bounds = boundsOfScreenPoints(polygon);
  return Math.max(bounds.maxX - bounds.minX, bounds.maxY - bounds.minY);
}

export interface LassoCandidate {
  id: string;
  /** Node position already projected to screen (canvas) pixels. */
  screen: ScreenPoint;
}

/**
 * Screen-space hit-test: returns the ids of every candidate whose projected
 * position falls inside the lasso polygon (or within ``snapPx`` of its edge).
 *
 * This is a pure REPLACE selection. It returns exactly the enclosed set and
 * never merges with a prior selection, so a lasso release hands the caller
 * the fresh enclosed ids.
 *
 * ``hiddenIds`` are skipped, but the caller is expected to pass the FULL node
 * set (not just the level-of-detail-drawn subset): a node culled from drawing
 * is still selectable if the user lassos its position.
 */
export function lassoSelectNodeIds(
  candidates: Iterable<LassoCandidate>,
  polygon: ScreenPoint[],
  options: { snapPx?: number; hiddenIds?: ReadonlySet<string> } = {},
): string[] {
  if (polygon.length < 3) return [];
  const snap = options.snapPx ?? 0;
  const hiddenIds = options.hiddenIds;
  const bounds = boundsOfScreenPoints(polygon);
  const ids: string[] = [];
  for (const candidate of candidates) {
    if (hiddenIds?.has(candidate.id)) continue;
    const [x, y] = candidate.screen;
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
    const inLooseBounds =
      x >= bounds.minX - snap &&
      x <= bounds.maxX + snap &&
      y >= bounds.minY - snap &&
      y <= bounds.maxY + snap;
    if (!inLooseBounds) continue;
    if (
      pointInPolygon(candidate.screen, polygon) ||
      (snap > 0 && distanceToPolyline(candidate.screen, polygon) <= snap)
    ) {
      ids.push(candidate.id);
    }
  }
  return ids;
}

/**
 * Decide whether a primary-button pointerdown should begin a lasso rather than
 * a pan/click. Mirrors the GPU handler: engage when the lasso toolbar toggle is
 * on OR Shift is held, but only when the press did not land on a node.
 */
export function shouldStartLasso(input: {
  onNode: boolean;
  lassoMode: boolean;
  shiftKey: boolean;
  button: number;
}): boolean {
  if (input.button !== 0) return false;
  if (input.onNode) return false;
  return input.lassoMode || input.shiftKey;
}

/** Freehand lasso path (open polyline) as an SVG ``d`` attribute. */
export function lassoPointsToSvgPath(points: ScreenPoint[]): string {
  if (points.length === 0) return "";
  const [first, ...rest] = points;
  const body = rest.map((point) => `L ${point[0]} ${point[1]}`).join(" ");
  return `M ${first[0]} ${first[1]} ${body}`;
}
