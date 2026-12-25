/**
 * Level-of-detail (LOD) culling for the canvas-2d fallback renderer.
 *
 * When WebGL is unavailable we draw the precomputed graph on
 * ``react-force-graph-2d`` (canvas-2d). That library redraws every node whose
 * ``nodeVisibility`` accessor returns ``true`` on each pan/zoom frame, with no
 * built-in viewport culling. Drawing a 15k-node graph every frame is too heavy,
 * so we cull to (a) the nodes inside the current viewport and (b) a
 * zoom-dependent budget of the highest-ranked nodes (``lod_rank`` 0 = most
 * important), mirroring the GPU path which only draws a fraction of the graph at
 * any zoom. These helpers are pure so the culling policy can be unit-tested.
 */

export interface LodViewport {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

export interface LodPoint {
  x?: number;
  y?: number;
  lod_rank?: number;
}

/** Axis-aligned bounds of a set of positioned points, or ``null`` when empty. */
export function computePointBounds(
  points: Iterable<{ x?: number; y?: number }>,
): LodViewport | null {
  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  let seen = false;
  for (const point of points) {
    const { x, y } = point;
    if (typeof x !== "number" || typeof y !== "number") continue;
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
    seen = true;
    if (x < minX) minX = x;
    if (y < minY) minY = y;
    if (x > maxX) maxX = x;
    if (y > maxY) maxY = y;
  }
  return seen ? { minX, minY, maxX, maxY } : null;
}

/** Area of a bounds rect (0 for a degenerate/point rect). */
export function boundsArea(bounds: LodViewport | null): number {
  if (!bounds) return 0;
  return (
    Math.max(0, bounds.maxX - bounds.minX) *
    Math.max(0, bounds.maxY - bounds.minY)
  );
}

/**
 * How many of the top-ranked nodes to draw at the current zoom.
 *
 * ``target`` is the desired per-frame draw budget when the whole graph is in
 * view (fully zoomed out). As the viewport shrinks (zooming in) the budget
 * grows in proportion to how much smaller the view is than the graph, because
 * viewport culling then bounds the drawn count instead. The result is clamped to
 * ``[target, total]``.
 */
export function lodRankBudget(
  graphArea: number,
  viewArea: number,
  target: number,
  total: number,
): number {
  if (total <= target) return total;
  if (!(graphArea > 0) || !(viewArea > 0)) return Math.min(target, total);
  const coverage = Math.min(1, viewArea / graphArea);
  const budget = Math.round(target / coverage);
  return Math.max(target, Math.min(total, budget));
}

/** True when a point lies within ``viewport`` expanded by ``pad`` on each side. */
export function pointInViewport(
  point: { x?: number; y?: number },
  viewport: LodViewport,
  pad: number,
): boolean {
  const { x, y } = point;
  if (typeof x !== "number" || typeof y !== "number") return false;
  return (
    x >= viewport.minX - pad &&
    x <= viewport.maxX + pad &&
    y >= viewport.minY - pad &&
    y <= viewport.maxY + pad
  );
}

/**
 * Whether a node should be drawn under the LOD policy: inside the (padded)
 * viewport AND within the rank budget. A ``null`` viewport (before the first
 * zoom event) falls back to rank-only culling so the first paint is still
 * bounded.
 */
export function isNodeDrawn(
  node: LodPoint,
  viewport: LodViewport | null,
  budget: number,
  pad: number,
): boolean {
  const rank = typeof node.lod_rank === "number" ? node.lod_rank : 0;
  if (rank >= budget) return false;
  if (!viewport) return true;
  return pointInViewport(node, viewport, pad);
}
