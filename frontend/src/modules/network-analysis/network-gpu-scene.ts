import { edgeSampleStride } from "./edgeDrawBudget";
import { outsideValidWindow } from "./graph-types";
import type { GraphEdge, GraphNode, ShapeMode } from "./types";
// Shared with the binary-gpu renderer through the gpu-graph package. The render
// plan routes between the two renderers by graph size, so they must stay
// visually interchangeable -- one definition, not a copy.
import {
  DEFAULT_LABEL_COLOR,
  DEFAULT_NODE_COLOR,
  DIM_EDGE_TINT_ALPHA,
  DIM_NODE_RIM_COLOR,
  EDGE_TINT_ALPHA,
  EDGE_WIDTH_PX,
  NODE_RIM_COLOR,
  NODE_RIM_WIDTH_PX,
  PATH_COLOR,
  PATH_EDGE_WIDTH_PX,
  SELECTED_NODE_COLOR,
  parseCssColor,
  type ViewportBounds,
} from "@lodge-labs/gpu-graph";
import {
  graphEndpointId,
  highlightedPathEdgeKeys,
  isHighlightedPathEdge,
} from "./networkPathGraph";

export type NetworkCanvasRenderer = "force" | "gpu";

export interface GpuNodeDatum {
  id: string;
  label: string;
  entityType: string;
  position: [number, number];
  radius: number;
  fillColor: [number, number, number, number];
  lineColor: [number, number, number, number];
  lineWidth: number;
  labelColor: [number, number, number, number];
  labelOffset: [number, number];
}

export interface GpuEdgeDatum {
  id: string;
  source: string;
  target: string;
  sourcePosition: [number, number];
  targetPosition: [number, number];
  color: [number, number, number, number];
  width: number;
}

export interface GpuLabelDatum {
  id: string;
  label: string;
  position: [number, number];
  color: [number, number, number, number];
  offset: [number, number];
}

export interface GpuNetworkScene {
  nodes: GpuNodeDatum[];
  edges: GpuEdgeDatum[];
  labels: GpuLabelDatum[];
  nodeById: Map<string, GpuNodeDatum>;
  bounds: { minX: number; minY: number; maxX: number; maxY: number };
  spacing: { scale: number; center: [number, number] };
  edgeStats: { total: number; rendered: number; hiddenByLod: number };
}

interface BuildGpuNetworkSceneArgs {
  nodes: GraphNode[];
  edges: GraphEdge[];
  highlightedPath: string[];
  highlightedNodeIds?: string[];
  selectedNodeId: string | null;
  hiddenIds?: ReadonlySet<string>;
  spotlightKeys?: ReadonlySet<string>;
  asOfEpochSeconds?: number | null;
  includeAllLabels: boolean;
  edgeLodLimit?: number | null;
  spacingScale?: number;
}

const MAX_ALL_LABELS = 5000;

export const MIN_GPU_GRAPH_SPACING_SCALE = 1;
export const MAX_GPU_GRAPH_SPACING_SCALE = 3;
// Identity: render raw projection coordinates so the on-screen world space
// equals the backend's stored x/y. That lets viewport-streamed windowing map
// the visible bounds straight to a backend bbox with no per-window unscaling
// (which would drift as the loaded set, and thus the scene center, changed).
// Visually a no-op: a uniform scale about the center is cancelled by zoomToFit.
export const DEFAULT_GPU_GRAPH_SPACING_SCALE = 1;

/** Bounding box of the laid-out nodes (projection coordinates), or null. */
export function boundsOfNodes(nodes: GraphNode[]): ViewportBounds | null {
  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const node of nodes) {
    const position = nodeGpuPosition(node);
    if (!position) continue;
    minX = Math.min(minX, position[0]);
    maxX = Math.max(maxX, position[0]);
    minY = Math.min(minY, position[1]);
    maxY = Math.max(maxY, position[1]);
  }
  if (!Number.isFinite(minX)) return null;
  return { minX, minY, maxX, maxY };
}

export function clampGpuGraphSpacingScale(value: unknown): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return DEFAULT_GPU_GRAPH_SPACING_SCALE;
  }
  return Math.min(
    MAX_GPU_GRAPH_SPACING_SCALE,
    Math.max(MIN_GPU_GRAPH_SPACING_SCALE, value),
  );
}

export function unscaleGpuGraphPosition(
  position: [number, number],
  spacing: GpuNetworkScene["spacing"],
): [number, number] {
  const scale = clampGpuGraphSpacingScale(spacing.scale);
  const [centerX, centerY] = spacing.center;
  return [
    centerX + (position[0] - centerX) / scale,
    centerY + (position[1] - centerY) / scale,
  ];
}

export function pinGraphNodePosition(
  node: GraphNode,
  position: [number, number],
): void {
  node.x = position[0];
  node.y = position[1];
  node.fx = position[0];
  node.fy = position[1];
}

export function nodeGpuPosition(node: GraphNode): [number, number] | null {
  const x = node.fx ?? node.x;
  const y = node.fy ?? node.y;
  if (typeof x !== "number" || typeof y !== "number") return null;
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  return [x, y];
}

export function canUseGpuNetworkCanvas(
  nodes: GraphNode[],
  shapeMode: ShapeMode,
): boolean {
  if (shapeMode !== "none") return false;
  if (nodes.length === 0) return false;
  return nodes.every((node) => nodeGpuPosition(node) !== null);
}

export function chooseNetworkCanvasRenderer(
  requested: NetworkCanvasRenderer | undefined,
  nodes: GraphNode[],
  shapeMode: ShapeMode,
): NetworkCanvasRenderer {
  if (requested === "gpu" && canUseGpuNetworkCanvas(nodes, shapeMode)) {
    return "gpu";
  }
  return "force";
}

export function buildGpuNetworkScene({
  nodes,
  edges,
  highlightedPath,
  highlightedNodeIds = [],
  selectedNodeId,
  hiddenIds,
  spotlightKeys,
  asOfEpochSeconds = null,
  includeAllLabels,
  edgeLodLimit = null,
  spacingScale,
}: BuildGpuNetworkSceneArgs): GpuNetworkScene {
  const highlightSet = new Set(highlightedPath);
  const nodeHighlightSet = new Set(highlightedNodeIds);
  const highlightedEdgeKeys = highlightedPathEdgeKeys(highlightedPath);
  const nodeById = new Map<string, GpuNodeDatum>();
  const scale = clampGpuGraphSpacingScale(spacingScale);
  let rawMinX = Number.POSITIVE_INFINITY;
  let rawMinY = Number.POSITIVE_INFINITY;
  let rawMaxX = Number.NEGATIVE_INFINITY;
  let rawMaxY = Number.NEGATIVE_INFINITY;

  for (const node of nodes) {
    const id = String(node.id);
    if (hiddenIds?.has(id)) continue;
    const position = nodeGpuPosition(node);
    if (!position) continue;
    const [x, y] = position;
    rawMinX = Math.min(rawMinX, x);
    rawMinY = Math.min(rawMinY, y);
    rawMaxX = Math.max(rawMaxX, x);
    rawMaxY = Math.max(rawMaxY, y);
  }

  const hasPositionedNodes = Number.isFinite(rawMinX);
  const spacingCenter: [number, number] = hasPositionedNodes
    ? [(rawMinX + rawMaxX) / 2, (rawMinY + rawMaxY) / 2]
    : [0, 0];
  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;

  for (const node of nodes) {
    const id = String(node.id);
    if (hiddenIds?.has(id)) continue;
    const position = nodeGpuPosition(node);
    if (!position) continue;

    const [x, y] = scaleGpuGraphPosition(position, spacingCenter, scale);
    minX = Math.min(minX, x);
    minY = Math.min(minY, y);
    maxX = Math.max(maxX, x);
    maxY = Math.max(maxY, y);

    const dim =
      id !== selectedNodeId &&
      (selectedNodeId !== null ||
        (!!spotlightKeys &&
          spotlightKeys.size > 0 &&
          !!node.entity_type &&
          !spotlightKeys.has(node.entity_type)));
    const isSelected = id === selectedNodeId;
    const isInPath = highlightSet.has(id);
    const isNodeHighlighted = nodeHighlightSet.has(id);
    const radius = Math.sqrt(node.val ?? 4) * 2;
    const fillColor: [number, number, number, number] = isSelected
      ? [...SELECTED_NODE_COLOR]
      : parseCssColor(node.color, DEFAULT_NODE_COLOR);
    if (dim) fillColor[3] = Math.round(fillColor[3] * 0.15);

    const lineColor: [number, number, number, number] =
      isInPath || isNodeHighlighted
        ? PATH_COLOR
        : dim
          ? DIM_NODE_RIM_COLOR
          : NODE_RIM_COLOR;

    nodeById.set(id, {
      id,
      label: node.label ?? id,
      entityType: node.entity_type,
      position: [x, y],
      radius,
      fillColor,
      lineColor,
      lineWidth: isNodeHighlighted ? 2 : isInPath ? 1.5 : NODE_RIM_WIDTH_PX,
      labelColor: isSelected
        ? SELECTED_NODE_COLOR
        : dim
          ? [255, 255, 255, selectedNodeId !== null ? 35 : 70]
          : DEFAULT_LABEL_COLOR,
      labelOffset: [0, radius + 4],
    });
  }

  const gpuNodes = Array.from(nodeById.values());
  const renderAllLabels = includeAllLabels && gpuNodes.length <= MAX_ALL_LABELS;
  const labels: GpuLabelDatum[] = [];
  for (const node of gpuNodes) {
    const isHighlighted =
      node.id === selectedNodeId ||
      highlightSet.has(node.id) ||
      nodeHighlightSet.has(node.id);
    if (!isHighlighted && !renderAllLabels) continue;
    labels.push({
      id: node.id,
      label: node.label,
      position: node.position,
      color: node.labelColor,
      offset: node.labelOffset,
    });
  }

  const gpuEdges: GpuEdgeDatum[] = [];
  let hiddenByLod = 0;
  const sampleStride = edgeSampleStride(edges.length, edgeLodLimit);
  edges.forEach((edge, index) => {
    const source = graphEndpointId(edge.source);
    const target = graphEndpointId(edge.target);
    const sourceNode = nodeById.get(source);
    const targetNode = nodeById.get(target);
    if (!sourceNode || !targetNode) return;

    const sourceDim =
      !!spotlightKeys &&
      spotlightKeys.size > 0 &&
      !!sourceNode.entityType &&
      !spotlightKeys.has(sourceNode.entityType);
    const targetDim =
      !!spotlightKeys &&
      spotlightKeys.size > 0 &&
      !!targetNode.entityType &&
      !spotlightKeys.has(targetNode.entityType);
    const inHighlightedPath = isHighlightedPathEdge(highlightedEdgeKeys, edge);
    const inHighlightedNodeEdge =
      nodeHighlightSet.has(source) && nodeHighlightSet.has(target);
    const incidentToSelected =
      selectedNodeId !== null &&
      (source === selectedNodeId || target === selectedNodeId);
    const lodProtected =
      inHighlightedPath || inHighlightedNodeEdge || incidentToSelected;
    if (!lodProtected && (sampleStride === 0 || index % sampleStride !== 0)) {
      hiddenByLod += 1;
      return;
    }

    gpuEdges.push({
      id: edge.id || `edge-${index}`,
      source,
      target,
      sourcePosition: sourceNode.position,
      targetPosition: targetNode.position,
      color:
        inHighlightedPath || inHighlightedNodeEdge
          ? PATH_COLOR
          : [
              sourceNode.fillColor[0],
              sourceNode.fillColor[1],
              sourceNode.fillColor[2],
              selectedNodeId !== null ||
              sourceDim ||
              targetDim ||
              highlightedEdgeKeys.size > 0 ||
              (asOfEpochSeconds != null &&
                outsideValidWindow(
                  edge.valid_from,
                  edge.valid_to,
                  asOfEpochSeconds,
                ))
                ? DIM_EDGE_TINT_ALPHA
                : EDGE_TINT_ALPHA,
            ],
      width:
        inHighlightedPath || inHighlightedNodeEdge
          ? PATH_EDGE_WIDTH_PX
          : EDGE_WIDTH_PX,
    });
  });

  if (gpuNodes.length === 0) {
    minX = -1;
    minY = -1;
    maxX = 1;
    maxY = 1;
  }

  return {
    nodes: gpuNodes,
    edges: gpuEdges,
    labels,
    nodeById,
    bounds: { minX, minY, maxX, maxY },
    spacing: { scale, center: spacingCenter },
    edgeStats: {
      total: edges.length,
      rendered: gpuEdges.length,
      hiddenByLod,
    },
  };
}

function scaleGpuGraphPosition(
  position: [number, number],
  center: [number, number],
  scale: number,
): [number, number] {
  return [
    center[0] + (position[0] - center[0]) * scale,
    center[1] + (position[1] - center[1]) * scale,
  ];
}
