import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { SolidPolygonLayer } from "@deck.gl/layers";

// Directed-edge arrowheads for the deck.gl network renderers.
//
// deck.gl's ``LineLayer`` draws undirected segments, so direction is carried by
// a companion triangle near each edge's target. The triangle vertices are
// computed directly in the SAME world coordinate space the edges render in, so
// the arrow is guaranteed to align with its edge. There is no icon-rotation or
// flipY convention to get wrong. Arrow size scales with the graph (it is a
// fraction of the typical edge length), so it stays proportionate at every zoom.

type Vec2 = readonly [number, number];
type Rgba = [number, number, number, number];

// Arrow length as a fraction of the median edge length (median, not mean: a
// hub-and-spoke neighborhood inside a large layout has short local edges while
// the graph's long-range edges drag the mean far above them), its width
// relative to its length, and the tip's standoff (as a fraction of the arrow
// length) so it clears the node without a pixel-space dependency.
const ARROW_LENGTH_FRACTION = 0.075;
const ARROW_WIDTH_RATIO = 0.62;
const ARROW_TIP_STANDOFF_RATIO = 0.2;
// Never let an arrow eat more than this fraction of a short edge.
const ARROW_MAX_EDGE_SHARE = 0.3;
// Arrows are direction hints next to nodes; cap their length at a small
// multiple of the median node radius so they can never dwarf the nodes they
// point at (the failure mode: hundreds of spokes wearing edge-scaled
// triangles merge into a solid disk around the hub).
const ARROW_MAX_NODE_RADIUS_MULTIPLE = 2.5;
// Skip arrows entirely on edges too short to carry a readable triangle.
const ARROW_MIN_EDGE_MULTIPLE = 1.6;

// Base-layer arrowheads are only drawn when the whole graph is at or under this
// many edges. Larger graphs would carpet the overview with triangles, so their
// arrows appear on the viewport-local (supplemental) edges once zoomed in.
export const ARROW_BASE_EDGE_LIMIT = 4_000;

export interface ArrowTriangle {
  polygon: [number, number][];
  fillColor: Rgba;
}

function median(values: number[]): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function medianEdgeLength(
  sourcePositions: ArrayLike<number>,
  targetPositions: ArrayLike<number>,
  count: number,
): number {
  const lengths: number[] = [];
  for (let i = 0; i < count; i += 1) {
    const dx = targetPositions[i * 3] - sourcePositions[i * 3];
    const dy = targetPositions[i * 3 + 1] - sourcePositions[i * 3 + 1];
    const len = Math.sqrt(dx * dx + dy * dy);
    if (len > 0) lengths.push(len);
  }
  return median(lengths);
}

/**
 * The world-space length of an arrowhead for a set of edges: a fraction of the
 * median edge length, capped at a small multiple of the median node radius so
 * arrows stay proportionate to the nodes they point at. Compute this once over
 * the WHOLE graph and reuse it for both the base and viewport-local layers so
 * arrows stay a single, stable size (and scale with zoom in lockstep with the
 * world-sized nodes) instead of shrinking whenever only short local edges are
 * on screen.
 */
export function edgeArrowWorldLength(
  sourcePositions: ArrayLike<number>,
  targetPositions: ArrayLike<number>,
  count: number,
  nodeRadii?: ArrayLike<number>,
): number {
  let length =
    medianEdgeLength(sourcePositions, targetPositions, count) *
    ARROW_LENGTH_FRACTION;
  if (nodeRadii && nodeRadii.length > 0) {
    const radii: number[] = [];
    for (let i = 0; i < nodeRadii.length; i += 1) {
      if (nodeRadii[i] > 0) radii.push(nodeRadii[i]);
    }
    const nodeCap = median(radii) * ARROW_MAX_NODE_RADIUS_MULTIPLE;
    if (nodeCap > 0) length = Math.min(length, nodeCap);
  }
  return length;
}

/**
 * Build one triangle per edge, tip pointing at the target, in world coordinates.
 * ``sourcePositions``/``targetPositions`` are the size-3 (x, y, z) buffers the
 * edge layers already build; ``colors`` is the size-4 edge colour buffer;
 * ``arrowLen`` is the world-space arrow length from ``edgeArrowWorldLength``.
 */
export function buildArrowTriangles(
  sourcePositions: ArrayLike<number>,
  targetPositions: ArrayLike<number>,
  colors: ArrayLike<number>,
  count: number,
  arrowLen: number,
): ArrowTriangle[] {
  if (arrowLen <= 0) return [];
  const standoff = arrowLen * ARROW_TIP_STANDOFF_RATIO;
  const triangles: ArrowTriangle[] = [];
  for (let i = 0; i < count; i += 1) {
    const sx = sourcePositions[i * 3];
    const sy = sourcePositions[i * 3 + 1];
    const tx = targetPositions[i * 3];
    const ty = targetPositions[i * 3 + 1];
    const dx = tx - sx;
    const dy = ty - sy;
    const len = Math.sqrt(dx * dx + dy * dy);
    if (len === 0) continue;
    if (len < arrowLen * ARROW_MIN_EDGE_MULTIPLE) continue;
    const ux = dx / len;
    const uy = dy / len;
    // Perpendicular (unit) for the triangle base.
    const px = -uy;
    const py = ux;
    const edgeArrowLen = Math.min(arrowLen, len * ARROW_MAX_EDGE_SHARE);
    const halfWidth = edgeArrowLen * ARROW_WIDTH_RATIO * 0.5;
    // Tip sits just short of the target so it lands on the node's edge.
    const tipX = tx - ux * standoff;
    const tipY = ty - uy * standoff;
    const baseX = tipX - ux * edgeArrowLen;
    const baseY = tipY - uy * edgeArrowLen;
    triangles.push({
      polygon: [
        [tipX, tipY],
        [baseX + px * halfWidth, baseY + py * halfWidth],
        [baseX - px * halfWidth, baseY - py * halfWidth],
      ],
      fillColor: [
        colors[i * 4],
        colors[i * 4 + 1],
        colors[i * 4 + 2],
        colors[i * 4 + 3],
      ],
    });
  }
  return triangles;
}

function arrowLayer(
  id: string,
  triangles: ArrowTriangle[],
): SolidPolygonLayer<ArrowTriangle> {
  return new SolidPolygonLayer<ArrowTriangle>({
    id,
    data: triangles,
    coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
    getPolygon: (t) => t.polygon,
    getFillColor: (t) => t.fillColor,
    pickable: false,
  });
}

interface BinaryArrowLayerArgs {
  id: string;
  count: number;
  sourcePositions: Float32Array;
  targetPositions: Float32Array;
  colors: Uint8ClampedArray;
  // World-space arrow length from ``edgeArrowWorldLength`` over the whole graph;
  // shared across the base and viewport-local layers for a stable size.
  arrowLen: number;
}

/** Arrowhead layer for the binary (packed-attribute) renderer. */
export function createBinaryEdgeArrowLayer({
  id,
  count,
  sourcePositions,
  targetPositions,
  colors,
  arrowLen,
}: BinaryArrowLayerArgs): SolidPolygonLayer<ArrowTriangle> {
  return arrowLayer(
    id,
    buildArrowTriangles(
      sourcePositions,
      targetPositions,
      colors,
      count,
      arrowLen,
    ),
  );
}

interface ObjectArrowLayerArgs<T> {
  id: string;
  data: readonly T[];
  getSourcePosition: (datum: T) => Vec2;
  getTargetPosition: (datum: T) => Vec2;
  getColor: (datum: T) => Rgba | Uint8Array;
}

/** Arrowhead layer for renderers that hold edges as an object array. */
export function createObjectEdgeArrowLayer<T>({
  id,
  data,
  getSourcePosition,
  getTargetPosition,
  getColor,
}: ObjectArrowLayerArgs<T>): SolidPolygonLayer<ArrowTriangle> {
  const count = data.length;
  const sourcePositions = new Float32Array(count * 3);
  const targetPositions = new Float32Array(count * 3);
  const colors = new Uint8ClampedArray(count * 4);
  for (let i = 0; i < count; i += 1) {
    const datum = data[i];
    const source = getSourcePosition(datum);
    const target = getTargetPosition(datum);
    sourcePositions[i * 3] = source[0];
    sourcePositions[i * 3 + 1] = source[1];
    targetPositions[i * 3] = target[0];
    targetPositions[i * 3 + 1] = target[1];
    const color = getColor(datum);
    colors[i * 4] = color[0];
    colors[i * 4 + 1] = color[1];
    colors[i * 4 + 2] = color[2];
    colors[i * 4 + 3] = color[3] ?? 255;
  }
  const arrowLen = edgeArrowWorldLength(
    sourcePositions,
    targetPositions,
    count,
  );
  return arrowLayer(
    id,
    buildArrowTriangles(
      sourcePositions,
      targetPositions,
      colors,
      count,
      arrowLen,
    ),
  );
}
