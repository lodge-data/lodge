/**
 * The GPU scene: everything the layers draw, as flat typed arrays.
 *
 * A scene is the hand-off between whatever decoded the data and deck.gl. Every
 * array is laid out the way the layers bind it as a vertex attribute, so a
 * layer update is a buffer upload and never a per-node JavaScript callback.
 * That is the difference between drawing a hundred thousand nodes and drawing
 * a million.
 */

import {
  colorToBuffer,
  DEFAULT_NODE_COLOR,
  EDGE_TINT_ALPHA,
  EDGE_WIDTH_PX,
  GRAPH_PALETTE,
  NODE_RIM_COLOR,
  NODE_RIM_WIDTH_PX,
} from "./colors.ts";
import type { GraphWindow } from "./streaming/source.ts";

/** The arrays the node, edge, arrow and overlay layers read. */
export interface GpuGraphScene {
  nodeCount: number;
  /** x, y, z per node (z is always 0 for a 2D layout). */
  nodePositions: Float32Array;
  /** World-space radius per node. */
  nodeRadii: Float32Array;
  /** RGBA bytes per node. */
  nodeFillColors: Uint8ClampedArray;
  nodeLineColors: Uint8ClampedArray;
  nodeLineWidths: Float32Array;
  /** x, y, z of each edge's source and target. */
  edgeSourcePositions: Float32Array;
  edgeTargetPositions: Float32Array;
  edgeColors: Uint8ClampedArray;
  /** Edge width in pixels. Its length is the drawn edge count. */
  edgeWidths: Float32Array;
}

/** A scene built from a window, plus what an interaction layer needs. */
export interface WindowScene extends GpuGraphScene {
  /** The window's stable node ids, index-aligned with the scene. */
  nodeIds: Uint32Array;
  /** Connections per node within the window, for label priority. */
  nodeDegree: Uint32Array;
}

export interface BuildWindowSceneOptions {
  /** RGBA used for a node with no color and no category. */
  defaultNodeColor?: [number, number, number, number];
  /** Category index to RGBA. Defaults to the built-in categorical palette. */
  palette?: ReadonlyArray<[number, number, number, number]>;
}

/** World radius for a node with no explicit radius, from its degree. Square
 *  root so area, not diameter, tracks connectivity. */
export function defaultNodeRadius(degree: number): number {
  return 1.5 + Math.sqrt(Math.max(0, degree)) * 0.9;
}

function windowDegrees(window: GraphWindow): Uint32Array {
  const degree = new Uint32Array(window.nodeCount);
  for (let edge = 0; edge < window.edgeCount; edge += 1) {
    const source = window.edges[edge * 2];
    const target = window.edges[edge * 2 + 1];
    if (source < window.nodeCount) degree[source] += 1;
    if (target < window.nodeCount) degree[target] += 1;
  }
  return degree;
}

function fillNodeColor(
  window: GraphWindow,
  index: number,
  out: Uint8ClampedArray,
  palette: ReadonlyArray<[number, number, number, number]>,
  fallback: [number, number, number, number],
): void {
  const offset = index * 4;
  if (window.colors) {
    out[offset] = window.colors[offset];
    out[offset + 1] = window.colors[offset + 1];
    out[offset + 2] = window.colors[offset + 2];
    out[offset + 3] = window.colors[offset + 3];
    return;
  }
  if (window.categories && palette.length > 0) {
    const color = palette[window.categories[index] % palette.length];
    colorToBuffer(out, offset, color);
    return;
  }
  colorToBuffer(out, offset, fallback);
}

/**
 * Lay a window out as GPU buffers.
 *
 * One pass over nodes and one over edges, no per-node objects. Edges inherit
 * their source node's hue at low alpha so cluster structure reads as colored
 * flows rather than a white blowout at every hub. Edges keep window order, so
 * a source that sorts them by importance lets a renderer draw a prefix.
 */
export function buildWindowScene(
  window: GraphWindow,
  options: BuildWindowSceneOptions = {},
): WindowScene {
  const count = window.nodeCount;
  const palette = options.palette ?? GRAPH_PALETTE;
  const fallback = options.defaultNodeColor ?? DEFAULT_NODE_COLOR;
  const degree = windowDegrees(window);

  const nodePositions = new Float32Array(count * 3);
  const nodeRadii = new Float32Array(count);
  const nodeFillColors = new Uint8ClampedArray(count * 4);
  const nodeLineColors = new Uint8ClampedArray(count * 4);
  const nodeLineWidths = new Float32Array(count);
  for (let index = 0; index < count; index += 1) {
    nodePositions[index * 3] = window.positions[index * 2];
    nodePositions[index * 3 + 1] = window.positions[index * 2 + 1];
    nodeRadii[index] = window.radii
      ? window.radii[index]
      : defaultNodeRadius(degree[index]);
    fillNodeColor(window, index, nodeFillColors, palette, fallback);
    colorToBuffer(nodeLineColors, index * 4, NODE_RIM_COLOR);
    nodeLineWidths[index] = NODE_RIM_WIDTH_PX;
  }

  const edgeSourcePositions = new Float32Array(window.edgeCount * 3);
  const edgeTargetPositions = new Float32Array(window.edgeCount * 3);
  const edgeColors = new Uint8ClampedArray(window.edgeCount * 4);
  const edgeWidths = new Float32Array(window.edgeCount);
  let drawn = 0;
  for (let edge = 0; edge < window.edgeCount; edge += 1) {
    const source = window.edges[edge * 2];
    const target = window.edges[edge * 2 + 1];
    if (source >= count || target >= count) continue;
    edgeSourcePositions[drawn * 3] = nodePositions[source * 3];
    edgeSourcePositions[drawn * 3 + 1] = nodePositions[source * 3 + 1];
    edgeTargetPositions[drawn * 3] = nodePositions[target * 3];
    edgeTargetPositions[drawn * 3 + 1] = nodePositions[target * 3 + 1];
    edgeColors[drawn * 4] = nodeFillColors[source * 4];
    edgeColors[drawn * 4 + 1] = nodeFillColors[source * 4 + 1];
    edgeColors[drawn * 4 + 2] = nodeFillColors[source * 4 + 2];
    edgeColors[drawn * 4 + 3] = EDGE_TINT_ALPHA;
    edgeWidths[drawn] = EDGE_WIDTH_PX;
    drawn += 1;
  }

  return {
    nodeCount: count,
    nodeIds: window.ids,
    nodeDegree: degree,
    nodePositions,
    nodeRadii,
    nodeFillColors,
    nodeLineColors,
    nodeLineWidths,
    edgeSourcePositions: edgeSourcePositions.subarray(0, drawn * 3),
    edgeTargetPositions: edgeTargetPositions.subarray(0, drawn * 3),
    edgeColors: edgeColors.subarray(0, drawn * 4),
    edgeWidths: edgeWidths.subarray(0, drawn),
  };
}
