import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { LineLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import {
  LABEL_FONT_FAMILY,
  LABEL_LINE_HEIGHT,
  type LabelRank,
} from "./labels.ts";
import { createBinaryEdgeArrowLayer } from "./edgeArrows.ts";
import {
  colorToBuffer,
  PATH_COLOR,
  PATH_EDGE_WIDTH_PX,
  SELECTED_LINE_COLOR,
  SELECTED_NODE_COLOR,
  TRANSPARENT,
} from "./colors.ts";
import type { GpuGraphScene } from "./scene.ts";

export const NODE_LAYER_ID = "network-binary-gpu-nodes";
export const EDGE_LAYER_ID = "network-binary-gpu-edges";
export const EDGE_ARROW_LAYER_ID = "network-binary-gpu-edge-arrows";
export const SUPPLEMENTAL_EDGE_LAYER_ID =
  "network-binary-gpu-supplemental-edges";
export const SUPPLEMENTAL_EDGE_ARROW_LAYER_ID =
  "network-binary-gpu-supplemental-edge-arrows";
export const SELECTED_GROUP_NODE_LAYER_ID =
  "network-binary-gpu-selected-group-nodes";
export const HIGHLIGHT_NODE_LAYER_ID = "network-binary-gpu-highlight-nodes";
export const HIGHLIGHT_EDGE_LAYER_ID = "network-binary-gpu-highlight-edges";
export const LABEL_LAYER_ID = "network-binary-gpu-labels";

// Constant screen gap below a node's (world-sized) bottom edge for its label.
export const LABEL_NODE_GAP_PX = 4;

/**
 * Cap on ambient label CANDIDATES, not on labels drawn.
 *
 * Overlap is resolved by ``declutterLabels``, so this no longer decides
 * readability. It bounds how much label text is decoded and ranked. Sized to
 * what fits on a screen it would cap what zooming can ever reveal, which is
 * the whole payoff of filtering on overlap instead of on a count. 400
 * candidates against a screen-bounded placed set
 * stays well inside the cost the declutter is budgeted for.
 */
export const AMBIENT_LABEL_BUDGET = 400;

/**
 * Visible-node count below which the zoom gate and viewport cull are skipped.
 *
 * A different question from the budget above, and it used to share its
 * constant: this asks "is the drawn set small enough that culling could only
 * make an already-sparse view look broken", not "how many names are worth
 * considering". Kept at the value that gate was tuned to, so raising the
 * budget does not silently move it.
 */
export const SMALL_VIEW_LABEL_LIMIT = 90;

/**
 * How many labels may be pinned at once.
 *
 * Pinned labels skip the overlap test, so the set must be bounded or the
 * bypass becomes the smear it exists to prevent. The highlight commands fill
 * it from arbitrary node-id lists with no cap of their own.
 */
export const PINNED_LABEL_BUDGET = 24;

/**
 * Label font size for the graph. Family and leading are shared and owned by
 * ``labels.ts``, because the glyph advance it measures with is only valid
 * for that family; only the size is a per-view call.
 */
export const LABEL_FONT_SIZE = 10;

// Screen-pixel clamps on world-sized node radii: at deep zoom a world radius
// times the view scale would otherwise cover the whole screen (a wall of
// circles); zoomed way out, dots would drop below a perceivable size. Exported
// because the draw-budget's coverage cap must predict the same clamped sizes
// the layers will actually render.
/**
 * Floor on a node's DRAWN radius.
 *
 * Radii are world-sized, so zooming out shrinks them without limit. At 0.75
 * a node was a sub-pixel speck sitting under a label pinned at 10 screen
 * pixels: the graph read as text scattered over an empty field rather than as
 * a network, which is the wrong impression of data that is mostly nodes.
 *
 * Raising it costs nothing. ``selectDrawNodeIndices`` computes its coverage
 * cap from THIS constant, so the two cannot drift: a bigger floor means each
 * node claims more of the screen-area budget, and the budget thins the drawn
 * set to compensate. At 3,500 nodes on a laptop viewport the count cap still
 * binds well before coverage does (0.75 covered about 0.6% of the screen and
 * 2.5 covers about 7%, against a 28% ceiling), so the same number of
 * instances is drawn, just legibly. The coverage cap is what keeps that true
 * if a denser view ever approaches the ceiling.
 */
export const NODE_RADIUS_MIN_PX = 2.5;
export const NODE_RADIUS_MAX_PX = 34;

export interface BinaryLayerAttribute {
  value: Float32Array | Uint8Array | Uint8ClampedArray;
  size: number;
}

export interface BinaryLayerData {
  length: number;
  attributes: Record<string, BinaryLayerAttribute>;
}

export interface GraphLabelDatum {
  id: string;
  label: string;
  position: [number, number, number];
  color: [number, number, number, number];
  offset: [number, number];
  /** What this label competes as when two land on the same pixels. Carried on
   *  the datum rather than inferred from which array it arrived in: the
   *  scene's own label set mixes selection labels in with ambient ones, so
   *  provenance is not the tier. */
  rank: LabelRank;
}

export function displayNodeLabel(
  label: string | null | undefined,
  id: string,
): string | null {
  const trimmed = label?.trim();
  if (trimmed?.startsWith("__overview:")) return null;
  if (!trimmed || trimmed === id) return null;
  return trimmed;
}

export function binaryLayerData(data: BinaryLayerData): never {
  return data as never;
}

export function createNodeLayer(
  scene: GpuGraphScene,
  nodePositions = scene.nodePositions,
) {
  return new ScatterplotLayer({
    id: NODE_LAYER_ID,
    data: binaryLayerData({
      length: scene.nodeCount,
      attributes: {
        getPosition: { value: nodePositions, size: 3 },
        getRadius: { value: scene.nodeRadii, size: 1 },
        getFillColor: { value: scene.nodeFillColors, size: 4 },
        getLineColor: { value: scene.nodeLineColors, size: 4 },
        getLineWidth: { value: scene.nodeLineWidths, size: 1 },
      },
    }),
    coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
    // World-space radii so nodes zoom/magnify with the graph (matching the
    // directed-edge arrowheads) instead of staying a fixed pixel size while
    // everything else scales, but clamped
    // in screen pixels so deep zoom can never tile the viewport with giant
    // discs, and overview dots never vanish below a visible size.
    radiusUnits: "common",
    radiusMinPixels: NODE_RADIUS_MIN_PX,
    radiusMaxPixels: NODE_RADIUS_MAX_PX,
    lineWidthUnits: "pixels",
    filled: true,
    stroked: true,
    pickable: true,
  });
}

export function createEdgeLayer(
  scene: GpuGraphScene,
  edgeSourcePositions = scene.edgeSourcePositions,
  edgeTargetPositions = scene.edgeTargetPositions,
) {
  return new LineLayer({
    id: EDGE_LAYER_ID,
    data: binaryLayerData({
      length: scene.edgeWidths.length,
      attributes: {
        getSourcePosition: { value: edgeSourcePositions, size: 3 },
        getTargetPosition: { value: edgeTargetPositions, size: 3 },
        getColor: { value: scene.edgeColors, size: 4 },
        getWidth: { value: scene.edgeWidths, size: 1 },
      },
    }),
    coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
    widthUnits: "pixels",
    pickable: false,
  });
}

// Direction arrowheads for the base edge set. Shares the edge layer's target
// positions/colours; angle + node standoff are derived from the source/target
// buffers (which follow node drags via the live-position overrides).
export function createEdgeArrowLayer(
  scene: GpuGraphScene,
  arrowLen: number,
  edgeSourcePositions = scene.edgeSourcePositions,
  edgeTargetPositions = scene.edgeTargetPositions,
) {
  return createBinaryEdgeArrowLayer({
    id: EDGE_ARROW_LAYER_ID,
    count: scene.edgeWidths.length,
    sourcePositions: edgeSourcePositions,
    targetPositions: edgeTargetPositions,
    colors: scene.edgeColors,
    arrowLen,
  });
}

// Anchor a node's label below its world-space bottom edge (+y renders down) so
// the label clears the world-sized node at every zoom, plus a small pixel gap.
export function nodeLabelAnchor(
  x: number,
  y: number,
  radius: number,
): { position: [number, number, number]; offset: [number, number] } {
  return { position: [x, y + radius, 0], offset: [0, LABEL_NODE_GAP_PX] };
}

export function createLabelLayer(labels: GraphLabelDatum[]) {
  return new TextLayer<GraphLabelDatum>({
    id: LABEL_LAYER_ID,
    data: labels,
    coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
    getPosition: (label) => label.position,
    getText: (label) => label.label,
    getColor: (label) => label.color,
    getPixelOffset: (label) => label.offset,
    getSize: LABEL_FONT_SIZE,
    fontFamily: LABEL_FONT_FAMILY,
    lineHeight: LABEL_LINE_HEIGHT,
    sizeUnits: "pixels",
    characterSet: "auto",
    fontSettings: {
      sdf: true,
      fontSize: 64,
      buffer: 8,
      radius: 12,
      cutoff: 0.25,
    },
    getTextAnchor: "middle",
    getAlignmentBaseline: "top",
    billboard: false,
    pickable: false,
  });
}

export function createHighlightNodeLayer(
  scene: GpuGraphScene,
  ids: string[],
  getNodeIndexById: (id: string) => number | undefined,
) {
  const positions = new Float32Array(ids.length * 3);
  const radii = new Float32Array(ids.length);
  const fillColors = new Uint8ClampedArray(ids.length * 4);
  const lineColors = new Uint8ClampedArray(ids.length * 4);
  const lineWidths = new Float32Array(ids.length);
  ids.forEach((id, overlayIndex) => {
    const nodeIndex = getNodeIndexById(id);
    if (nodeIndex == null) return;
    const sourceOffset = nodeIndex * 3;
    const targetOffset = overlayIndex * 3;
    positions[targetOffset] = scene.nodePositions[sourceOffset];
    positions[targetOffset + 1] = scene.nodePositions[sourceOffset + 1];
    positions[targetOffset + 2] = 0;
    radii[overlayIndex] = Math.max(5, scene.nodeRadii[nodeIndex] + 3);
    colorToBuffer(fillColors, overlayIndex * 4, TRANSPARENT);
    colorToBuffer(lineColors, overlayIndex * 4, SELECTED_LINE_COLOR);
    lineWidths[overlayIndex] = 2.5;
  });
  return new ScatterplotLayer({
    id: HIGHLIGHT_NODE_LAYER_ID,
    data: binaryLayerData({
      length: ids.length,
      attributes: {
        getPosition: { value: positions, size: 3 },
        getRadius: { value: radii, size: 1 },
        getFillColor: { value: fillColors, size: 4 },
        getLineColor: { value: lineColors, size: 4 },
        getLineWidth: { value: lineWidths, size: 1 },
      },
    }),
    coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
    radiusUnits: "common",
    lineWidthUnits: "pixels",
    filled: false,
    stroked: true,
    pickable: false,
  });
}

export function createSelectedGroupNodeLayer(
  scene: GpuGraphScene,
  ids: string[],
  getNodeIndexById: (id: string) => number | undefined,
) {
  const positions = new Float32Array(ids.length * 3);
  const radii = new Float32Array(ids.length);
  const fillColors = new Uint8ClampedArray(ids.length * 4);
  const lineColors = new Uint8ClampedArray(ids.length * 4);
  const lineWidths = new Float32Array(ids.length);
  ids.forEach((id, overlayIndex) => {
    const nodeIndex = getNodeIndexById(id);
    if (nodeIndex == null) return;
    const sourceOffset = nodeIndex * 3;
    const targetOffset = overlayIndex * 3;
    const radius = scene.nodeRadii[nodeIndex] ?? 0;
    positions[targetOffset] = scene.nodePositions[sourceOffset];
    positions[targetOffset + 1] = scene.nodePositions[sourceOffset + 1];
    positions[targetOffset + 2] = 0;
    radii[overlayIndex] = radius <= 0 ? 0 : Math.max(4.5, radius + 1.5);
    colorToBuffer(fillColors, overlayIndex * 4, SELECTED_NODE_COLOR);
    colorToBuffer(lineColors, overlayIndex * 4, SELECTED_LINE_COLOR);
    lineWidths[overlayIndex] = radius <= 0 ? 0 : 1.5;
  });
  return new ScatterplotLayer({
    id: SELECTED_GROUP_NODE_LAYER_ID,
    data: binaryLayerData({
      length: ids.length,
      attributes: {
        getPosition: { value: positions, size: 3 },
        getRadius: { value: radii, size: 1 },
        getFillColor: { value: fillColors, size: 4 },
        getLineColor: { value: lineColors, size: 4 },
        getLineWidth: { value: lineWidths, size: 1 },
      },
    }),
    coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
    radiusUnits: "common",
    lineWidthUnits: "pixels",
    filled: true,
    stroked: true,
    pickable: false,
  });
}

export function sameIdSet(
  ids: readonly string[],
  expected: ReadonlySet<string> | null,
) {
  if (!expected || ids.length !== expected.size) return false;
  for (const id of ids) {
    if (!expected.has(id)) return false;
  }
  return true;
}

export function createHighlightEdgeLayer(
  scene: GpuGraphScene,
  path: string[],
  getNodeIndexById: (id: string) => number | undefined,
) {
  const edgeCount = Math.max(0, path.length - 1);
  const sourcePositions = new Float32Array(edgeCount * 3);
  const targetPositions = new Float32Array(edgeCount * 3);
  const colors = new Uint8ClampedArray(edgeCount * 4);
  const widths = new Float32Array(edgeCount);
  for (let index = 1; index < path.length; index += 1) {
    const edgeIndex = index - 1;
    const sourceIndex = getNodeIndexById(path[index - 1]);
    const targetIndex = getNodeIndexById(path[index]);
    if (sourceIndex == null || targetIndex == null) continue;
    const edgeOffset = edgeIndex * 3;
    const sourceOffset = sourceIndex * 3;
    const targetOffset = targetIndex * 3;
    sourcePositions[edgeOffset] = scene.nodePositions[sourceOffset];
    sourcePositions[edgeOffset + 1] = scene.nodePositions[sourceOffset + 1];
    sourcePositions[edgeOffset + 2] = 0;
    targetPositions[edgeOffset] = scene.nodePositions[targetOffset];
    targetPositions[edgeOffset + 1] = scene.nodePositions[targetOffset + 1];
    targetPositions[edgeOffset + 2] = 0;
    colorToBuffer(colors, edgeIndex * 4, PATH_COLOR);
    widths[edgeIndex] = PATH_EDGE_WIDTH_PX;
  }
  return new LineLayer({
    id: HIGHLIGHT_EDGE_LAYER_ID,
    data: binaryLayerData({
      length: edgeCount,
      attributes: {
        getSourcePosition: { value: sourcePositions, size: 3 },
        getTargetPosition: { value: targetPositions, size: 3 },
        getColor: { value: colors, size: 4 },
        getWidth: { value: widths, size: 1 },
      },
    }),
    coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
    widthUnits: "pixels",
    pickable: false,
  });
}
