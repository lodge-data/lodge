/**
 * Squeezing the empty space out of a subset, without redrawing it.
 *
 * Layout positions are computed server-side for the WHOLE graph, and a subset
 * inherits them. Filter three hundred thousand nodes down to a handful and the
 * survivors keep the coordinates they had when their neighbours were still
 * there, so they sit as far apart as they ever did with nothing in between.
 *
 * No camera change fixes that. Zoom is a uniform transform, and the two things
 * an operator wants -- nodes drawn large, and nodes close together -- pull
 * against each other under any uniform transform: a node's drawn radius is
 * clamped, so past the zoom where it stops growing, zooming further only grows
 * the gaps. Big AND close requires changing the distances themselves.
 *
 * Which is not the same as relaying the subset out. A force pass would invent
 * a new arrangement, and the arrangement is information: it came from the full
 * graph's structure and an operator has usually just been looking at it. So
 * this compacts rather than re-solves. Each axis is treated independently:
 * sort the coordinates actually in use, walk them in order, and cap how far
 * apart consecutive ones may be. Everything closer than the cap is left
 * exactly as it was.
 *
 * That gives the property worth having: relative order is preserved on both
 * axes, near neighbours keep their spacing and their direction from each
 * other, and only the voids -- the space where filtered-out nodes used to be
 * -- collapse. The shape survives; the emptiness does not.
 *
 * It is deliberately not a simulation. There is no iteration, no convergence
 * and no randomness, so a subset compacts to the same picture every time it is
 * shown, which is what keeps a precomputed layout feeling precomputed.
 */

/** Two coordinates closer than this are the same knot. Guards against a
 *  degenerate mapping when many nodes share an exact position. */
const COORDINATE_EPSILON = 1e-9;

/**
 * A monotonic old-coordinate to new-coordinate mapping, as matched knots.
 *
 * Held as two parallel sorted arrays rather than a closure per axis: the
 * mapping is applied once per node per axis, and a binary search over typed
 * arrays keeps that a few comparisons rather than an allocation.
 */
export interface AxisCompaction {
  from: Float64Array;
  to: Float64Array;
}

/**
 * Build the mapping for one axis.
 *
 * ``values`` need not be sorted or unique; only the coordinates actually in
 * use should be passed, because a gap is only empty if nothing occupies it.
 */
export function buildAxisCompaction(
  values: readonly number[],
  maxGap: number,
): AxisCompaction | null {
  if (values.length === 0 || !(maxGap > 0)) return null;
  const sorted = [...values].sort((a, b) => a - b);

  const from: number[] = [sorted[0]!];
  const to: number[] = [sorted[0]!];
  for (let index = 1; index < sorted.length; index += 1) {
    const value = sorted[index]!;
    const previous = from[from.length - 1]!;
    const gap = value - previous;
    if (gap <= COORDINATE_EPSILON) continue;
    // Gaps at or under the cap are untouched, which is what preserves local
    // spacing; only the voids are pulled in.
    to.push(to[to.length - 1]! + Math.min(gap, maxGap));
    from.push(value);
  }
  if (from.length < 2) return null;
  return { from: Float64Array.from(from), to: Float64Array.from(to) };
}

/**
 * Map one coordinate through the compaction.
 *
 * Values between knots are interpolated so a node that was a third of the way
 * across a gap stays a third of the way across the compacted one, and values
 * outside the knots are carried by the end offset rather than clamped onto it
 * -- a hidden node must not pile up on the subset's edge.
 */
export function compactCoordinate(
  axis: AxisCompaction,
  value: number,
): number {
  const { from, to } = axis;
  const last = from.length - 1;
  if (value <= from[0]!) return to[0]! + (value - from[0]!);
  if (value >= from[last]!) return to[last]! + (value - from[last]!);

  let low = 0;
  let high = last;
  while (high - low > 1) {
    const mid = (low + high) >> 1;
    if (from[mid]! <= value) low = mid;
    else high = mid;
  }
  const span = from[high]! - from[low]!;
  if (span <= COORDINATE_EPSILON) return to[low]!;
  const t = (value - from[low]!) / span;
  return to[low]! + t * (to[high]! - to[low]!);
}

/**
 * Largest subset that is compacted.
 *
 * Above this the view is a graph rather than a subset: its layout is dense
 * enough that there are no voids to remove, and the whole-graph arrangement is
 * the thing an operator is reading. The bound also keeps the two extra passes
 * over the node buffer off the path that draws three hundred thousand nodes.
 */
export const SUBSET_COMPACTION_MAX_NODES = 2_000;

/**
 * How far apart neighbours may end up, in node DIAMETERS.
 *
 * Expressed in node widths rather than layout units so the result reads the
 * same whatever the graph is sized by: close enough that the camera fit draws
 * nodes near their maximum size, far enough that edges between them are still
 * visible as edges.
 */
export const SUBSET_COMPACTION_GAP_DIAMETERS = 3;

/** Compact visible positions in place before deriving edge buffers and camera bounds. */
export function compactVisibleNodePositions(
  positions: Float32Array,
  radii: Float32Array,
  visibleCount: number,
  hasVisibleOverride: boolean,
): { minX: number; minY: number; maxX: number; maxY: number } | null {
  if (hasVisibleOverride || visibleCount < 2 || visibleCount > SUBSET_COMPACTION_MAX_NODES) {
    return null;
  }
  let maxRadius = 0;
  const visibleX: number[] = [];
  const visibleY: number[] = [];
  for (let index = 0; index < radii.length; index += 1) {
    const radius = radii[index] ?? 0;
    if (radius <= 0) continue;
    maxRadius = Math.max(maxRadius, radius);
    visibleX.push(positions[index * 3]!);
    visibleY.push(positions[index * 3 + 1]!);
  }
  const maxGap = maxRadius * SUBSET_COMPACTION_GAP_DIAMETERS * 2;
  const axisX = buildAxisCompaction(visibleX, maxGap);
  const axisY = buildAxisCompaction(visibleY, maxGap);
  if (!axisX && !axisY) return null;
  const bounds = {
    minX: Number.POSITIVE_INFINITY, minY: Number.POSITIVE_INFINITY,
    maxX: Number.NEGATIVE_INFINITY, maxY: Number.NEGATIVE_INFINITY,
  };
  for (let index = 0; index < radii.length; index += 1) {
    const offset = index * 3;
    if (axisX) positions[offset] = compactCoordinate(axisX, positions[offset]!);
    if (axisY) positions[offset + 1] = compactCoordinate(axisY, positions[offset + 1]!);
    if ((radii[index] ?? 0) > 0) {
      const x = positions[offset]!;
      const y = positions[offset + 1]!;
      bounds.minX = Math.min(bounds.minX, x);
      bounds.minY = Math.min(bounds.minY, y);
      bounds.maxX = Math.max(bounds.maxX, x);
      bounds.maxY = Math.max(bounds.maxY, y);
    }
  }
  return bounds;
}
