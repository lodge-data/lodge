import { outsideValidWindow } from "./graph-types";
import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { LineLayer } from "@deck.gl/layers";
import {
  nodeGpuPosition,
} from "./network-gpu-scene";
import { supplementalEdgeVisible } from "./network-render-plan";
import {
  createBinaryEdgeArrowLayer,
  colorToBuffer,
  DIM_EDGE_COLOR,
  DIM_EDGE_TINT_ALPHA,
  EDGE_COLOR,
  EDGE_TINT_ALPHA,
  EDGE_WIDTH_PX,
  edgeTint,
  scaleGpuGraphPosition,
  binaryLayerData,
  SUPPLEMENTAL_EDGE_ARROW_LAYER_ID,
  SUPPLEMENTAL_EDGE_LAYER_ID,
  type ViewportBounds,
} from "@lodge-labs/gpu-graph";
import type { GraphEdge, GraphNode } from "./types";
import type { BinaryGpuScene } from "./binaryGpuScene";
import { graphEndpointId } from "./networkPathGraph";

const LOCAL_EDGE_MIN_RENDER_LIMIT = 6_000;
const LOCAL_EDGE_MAX_VIEWPORT_SPAN = 2.4;
const LOCAL_EDGE_VIEWPORT_MARGIN = 0.9;
// Below this fraction of the graph's extent the viewport is "zoomed into a region"
// rather than showing the whole graph. There we draw every edge with at least one
// endpoint on screen, so a visible node is never severed from off-screen neighbors.
// At/above it (the fit-to-graph overview) we keep the tight local-edge policy so the
// full view stays legible instead of collapsing into a hairball.
const LOCAL_EDGE_ONE_ENDPOINT_VIEW_FRACTION = 0.9;

export interface SupplementalEdgeLayerData {
  edgeSourcePositions: Float32Array;
  edgeTargetPositions: Float32Array;
  edgeColors: Uint8ClampedArray;
  edgeWidths: Float32Array;
  total: number;
  rendered: number;
  hiddenByLod: number;
  hiddenByFilter: number;
  hiddenByViewport: number;
}

export const EMPTY_SUPPLEMENTAL_EDGE_LAYER_DATA: SupplementalEdgeLayerData = {
  edgeSourcePositions: new Float32Array(0),
  edgeTargetPositions: new Float32Array(0),
  edgeColors: new Uint8ClampedArray(0),
  edgeWidths: new Float32Array(0),
  total: 0,
  rendered: 0,
  hiddenByLod: 0,
  hiddenByFilter: 0,
  hiddenByViewport: 0,
};

export function buildSupplementalEdgeLayerData({
  scene,
  nodes,
  edges,
  bounds,
  edgeLodLimit,
  hiddenIds,
  spotlightKeys,
  dimEdges = false,
  asOfEpochSeconds = null,
}: {
  scene: BinaryGpuScene;
  nodes: readonly GraphNode[];
  edges: readonly GraphEdge[];
  bounds: ViewportBounds | null;
  edgeLodLimit: number | null;
  hiddenIds?: ReadonlySet<string>;
  spotlightKeys?: ReadonlySet<string>;
  dimEdges?: boolean;
  asOfEpochSeconds?: number | null;
}): SupplementalEdgeLayerData {
  const empty = {
    edgeSourcePositions: new Float32Array(0),
    edgeTargetPositions: new Float32Array(0),
    edgeColors: new Uint8ClampedArray(0),
    edgeWidths: new Float32Array(0),
    total: edges.length,
    rendered: 0,
    hiddenByLod: 0,
    hiddenByFilter: 0,
    hiddenByViewport: edges.length,
  };
  if (!bounds || edges.length === 0) return empty;

  const localEdgeLimit =
    edgeLodLimit === null
      ? Number.POSITIVE_INFINITY
      : Math.max(edgeLodLimit, LOCAL_EDGE_MIN_RENDER_LIMIT);
  const viewportWidth = Math.max(bounds.maxX - bounds.minX, 1);
  const viewportHeight = Math.max(bounds.maxY - bounds.minY, 1);
  const paddedBounds = {
    minX: bounds.minX - viewportWidth * LOCAL_EDGE_VIEWPORT_MARGIN,
    maxX: bounds.maxX + viewportWidth * LOCAL_EDGE_VIEWPORT_MARGIN,
    minY: bounds.minY - viewportHeight * LOCAL_EDGE_VIEWPORT_MARGIN,
    maxY: bounds.maxY + viewportHeight * LOCAL_EDGE_VIEWPORT_MARGIN,
  };
  const maxLocalEdgeLength =
    Math.max(viewportWidth, viewportHeight) * LOCAL_EDGE_MAX_VIEWPORT_SPAN;
  const maxLocalEdgeLengthSq = maxLocalEdgeLength * maxLocalEdgeLength;
  // When zoomed into a region (viewport smaller than the graph), an edge should show
  // if either endpoint is on screen -- even a long edge to an off-screen neighbor.
  // At the fit-to-graph overview we keep the midpoint+length policy instead.
  const graphWidth = scene.bounds
    ? scene.bounds.maxX - scene.bounds.minX
    : Infinity;
  const graphHeight = scene.bounds
    ? scene.bounds.maxY - scene.bounds.minY
    : Infinity;
  const drawOneEndpointEdges =
    viewportWidth < graphWidth * LOCAL_EDGE_ONE_ENDPOINT_VIEW_FRACTION ||
    viewportHeight < graphHeight * LOCAL_EDGE_ONE_ENDPOINT_VIEW_FRACTION;
  const maxRenderable = Number.isFinite(localEdgeLimit)
    ? Math.min(edges.length, localEdgeLimit)
    : edges.length;
  const edgeSourcePositions = new Float32Array(maxRenderable * 3);
  const edgeTargetPositions = new Float32Array(maxRenderable * 3);
  const edgeColors = new Uint8ClampedArray(maxRenderable * 4);
  const edgeWidths = new Float32Array(maxRenderable);
  const hasSpotlight = !!spotlightKeys && spotlightKeys.size > 0;
  const localNodeById = new Map<string, GraphNode>();
  for (const node of nodes) localNodeById.set(node.id, node);
  const localPosition = (id: string): [number, number] | null => {
    const node = localNodeById.get(id);
    const position = node ? nodeGpuPosition(node) : null;
    return position
      ? scaleGpuGraphPosition(
          position,
          scene.spacing.center,
          scene.spacing.scale,
        )
      : null;
  };
  let rendered = 0;
  let hiddenByLod = 0;
  let hiddenByFilter = 0;
  let hiddenByViewport = 0;

  for (const edge of edges) {
    const sourceId = graphEndpointId(edge.source);
    const targetId = graphEndpointId(edge.target);
    const sourceIndex = scene.getNodeIndexById(sourceId);
    const targetIndex = scene.getNodeIndexById(targetId);
    const sourcePosition =
      sourceIndex == null
        ? localPosition(sourceId)
        : ([
            scene.nodePositions[sourceIndex * 3],
            scene.nodePositions[sourceIndex * 3 + 1],
          ] as [number, number]);
    const targetPosition =
      targetIndex == null
        ? localPosition(targetId)
        : ([
            scene.nodePositions[targetIndex * 3],
            scene.nodePositions[targetIndex * 3 + 1],
          ] as [number, number]);
    if (!sourcePosition || !targetPosition) {
      hiddenByFilter += 1;
      continue;
    }
    if (hiddenIds?.has(sourceId) || hiddenIds?.has(targetId)) {
      hiddenByFilter += 1;
      continue;
    }
    const [sx, sy] = sourcePosition;
    const [tx, ty] = targetPosition;
    if (
      !supplementalEdgeVisible(
        sx,
        sy,
        tx,
        ty,
        paddedBounds,
        drawOneEndpointEdges,
        maxLocalEdgeLengthSq,
      )
    ) {
      hiddenByViewport += 1;
      continue;
    }
    if (rendered >= localEdgeLimit) {
      hiddenByLod += 1;
      continue;
    }
    const edgeOffset = rendered * 3;
    edgeSourcePositions[edgeOffset] = sx;
    edgeSourcePositions[edgeOffset + 1] = sy;
    edgeSourcePositions[edgeOffset + 2] = 0;
    edgeTargetPositions[edgeOffset] = tx;
    edgeTargetPositions[edgeOffset + 1] = ty;
    edgeTargetPositions[edgeOffset + 2] = 0;
    const spotlightDim =
      hasSpotlight &&
      (!spotlightKeys?.has(
        sourceIndex == null
          ? (localNodeById.get(sourceId)?.entity_type ?? "entity")
          : scene.getNodeEntityType(sourceIndex),
      ) ||
        !spotlightKeys.has(
          targetIndex == null
            ? (localNodeById.get(targetId)?.entity_type ?? "entity")
            : scene.getNodeEntityType(targetIndex),
        ));
    const asOfDim =
      asOfEpochSeconds != null &&
      outsideValidWindow(edge.valid_from, edge.valid_to, asOfEpochSeconds);
    const dim = spotlightDim || asOfDim;
    // Tint viewport-local edges with the source node's fill hue (matching the
    // base edge layer); fall back to the neutral edge color when the source is
    // a local-only node with no scene fill entry.
    if (sourceIndex == null) {
      colorToBuffer(
        edgeColors,
        rendered * 4,
        dim || dimEdges ? DIM_EDGE_COLOR : EDGE_COLOR,
      );
    } else {
      const sourceColorOffset = sourceIndex * 4;
      colorToBuffer(
        edgeColors,
        rendered * 4,
        edgeTint(
          scene.nodeFillColors[sourceColorOffset],
          scene.nodeFillColors[sourceColorOffset + 1],
          scene.nodeFillColors[sourceColorOffset + 2],
          dim || dimEdges ? DIM_EDGE_TINT_ALPHA : EDGE_TINT_ALPHA,
        ),
      );
    }
    edgeWidths[rendered] = EDGE_WIDTH_PX;
    rendered += 1;
  }

  return {
    edgeSourcePositions: edgeSourcePositions.subarray(0, rendered * 3),
    edgeTargetPositions: edgeTargetPositions.subarray(0, rendered * 3),
    edgeColors: edgeColors.subarray(0, rendered * 4),
    edgeWidths: edgeWidths.subarray(0, rendered),
    total: edges.length,
    rendered,
    hiddenByLod,
    hiddenByFilter,
    hiddenByViewport,
  };
}

export function createSupplementalEdgeLayer(data: SupplementalEdgeLayerData) {
  return new LineLayer({
    id: SUPPLEMENTAL_EDGE_LAYER_ID,
    data: binaryLayerData({
      length: data.rendered,
      attributes: {
        getSourcePosition: { value: data.edgeSourcePositions, size: 3 },
        getTargetPosition: { value: data.edgeTargetPositions, size: 3 },
        getColor: { value: data.edgeColors, size: 4 },
        getWidth: { value: data.edgeWidths, size: 1 },
      },
    }),
    coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
    widthUnits: "pixels",
    pickable: false,
  });
}

// Direction arrowheads for the viewport-local (supplemental) edges. Always drawn
// when supplemental edges are present since that set is already viewport-bounded.
export function createSupplementalEdgeArrowLayer(
  data: SupplementalEdgeLayerData,
  arrowLen: number,
) {
  return createBinaryEdgeArrowLayer({
    id: SUPPLEMENTAL_EDGE_ARROW_LAYER_ID,
    count: data.rendered,
    sourcePositions: data.edgeSourcePositions,
    targetPositions: data.edgeTargetPositions,
    colors: data.edgeColors,
    arrowLen,
  });
}
