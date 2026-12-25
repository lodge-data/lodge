import {
  type ViewportBounds,
} from "@lodge-labs/gpu-graph";
/**
 * Pure render-target policy for the network canvas, kept dependency-free so it
 * is unit-testable without importing the deck.gl / react-force-graph renderers
 * (which touch ``window`` at module load).
 */

// Type-only import: erased at compile time, so this module stays runtime-pure.

/** Node count at/above which the GPU path uses the packed binary canvas. */
export const BINARY_GPU_NODE_THRESHOLD = 1_000;

/** The concrete renderer the router should mount. */
export type NetworkRenderPlan = "force-static" | "binary-gpu" | "gpu" | "force";

/**
 * ``binaryGraph`` and the ``gpu`` renderer choice both require a WebGL (deck.gl)
 * canvas with precomputed positions. When WebGL is unavailable those targets
 * degrade to ``force-static``: the canvas-2d force renderer drawing the same
 * precomputed layout frozen, regardless of node count, instead of a black
 * canvas. Graphs that already render on the force layout (no positions, or a
 * shape mode the GPU path can't do) are canvas-2d anyway and are untouched.
 */
export function resolveNetworkRenderPlan(args: {
  webglAvailable: boolean;
  hasBinaryGraph: boolean;
  nodeCount: number;
  gpuCapable: boolean;
}): NetworkRenderPlan {
  const deckTarget = args.hasBinaryGraph || args.gpuCapable;
  if (!args.webglAvailable && deckTarget) return "force-static";
  if (args.hasBinaryGraph) return "binary-gpu";
  if (args.gpuCapable) {
    return args.nodeCount >= BINARY_GPU_NODE_THRESHOLD ? "binary-gpu" : "gpu";
  }
  return "force";
}

/**
 * Whether a supplemental (viewport-local) edge should be drawn on the binary GPU
 * path, kept pure so the policy is unit-testable without the deck.gl renderer.
 *
 * ``oneEndpoint`` is set when the viewport shows only part of the graph (zoomed
 * into a region): there an edge is drawn if *either* endpoint is in the padded
 * viewport, at any length, so a visible node is never severed from its
 * off-screen neighbors. At the fit-to-graph overview the tighter policy applies
 * -- only a short edge whose midpoint is in view -- so the whole-graph view stays
 * legible instead of collapsing into a hairball of long spans.
 */
export function supplementalEdgeVisible(
  sx: number,
  sy: number,
  tx: number,
  ty: number,
  padded: ViewportBounds,
  oneEndpoint: boolean,
  maxLengthSq: number,
): boolean {
  const inRect = (x: number, y: number): boolean =>
    x >= padded.minX &&
    x <= padded.maxX &&
    y >= padded.minY &&
    y <= padded.maxY;
  if (oneEndpoint) return inRect(sx, sy) || inRect(tx, ty);
  const midpointX = (sx + tx) / 2;
  const midpointY = (sy + ty) / 2;
  if (!inRect(midpointX, midpointY)) return false;
  const dx = sx - tx;
  const dy = sy - ty;
  return dx * dx + dy * dy <= maxLengthSq;
}

/**
 * react-force-graph props that freeze the physics simulation so it draws the
 * supplied positions instead of laying the graph out. ``warmupTicks`` runs
 * synchronously before the first paint, so 0 is essential for a 15k-node graph.
 */
export function frozenSimulationProps(staticLayout: boolean): {
  warmupTicks: number;
  cooldownTicks: number;
} {
  return staticLayout
    ? { warmupTicks: 0, cooldownTicks: 0 }
    : { warmupTicks: 300, cooldownTicks: 100 };
}
