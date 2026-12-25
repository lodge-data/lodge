import { edgeSampleStride } from "./edgeDrawBudget";
import { outsideValidWindow } from "./graph-types";
import type { UnsignedMetricArray } from "./network-binary-format";
import { nodeGpuPosition } from "./network-gpu-scene";
import { clampGpuGraphSpacingScale } from "./network-gpu-scene";
import type { GpuNetworkScene } from "./network-gpu-scene";
import type { GraphEdge, GraphNode } from "./types";
import {
  colorToBuffer,
  DEFAULT_LABEL_COLOR,
  DEFAULT_NODE_COLOR,
  DIM_EDGE_TINT_ALPHA,
  DIM_NODE_RIM_COLOR,
  EDGE_TINT_ALPHA,
  EDGE_WIDTH_PX,
  edgeTint,
  parseCssColor,
  NODE_RIM_COLOR,
  NODE_RIM_WIDTH_PX,
  PATH_COLOR,
  PATH_EDGE_WIDTH_PX,
  scaleGpuGraphPosition,
  SELECTED_NODE_COLOR,
  TRANSPARENT,
  dimColor,
  AMBIENT_LABEL_BUDGET,
  displayNodeLabel,
  PINNED_LABEL_BUDGET,
  nodeLabelAnchor,
  type GraphLabelDatum,
  type GpuGraphScene,
} from "@lodge-labs/gpu-graph";
import {
  graphEndpointId,
  highlightedPathEdgeKeys,
  isHighlightedPathEdge,
} from "./networkPathGraph";

const MAX_ALL_LABELS = 5000;
export const EMPTY_GRAPH_NODES: GraphNode[] = [];
export const EMPTY_GRAPH_EDGES: GraphEdge[] = [];

/** Lodge's scene: the package's GPU buffers plus what the network panes need
 *  to resolve ids, labels and entity types against them. */
export interface BinaryGpuScene extends GpuGraphScene {
  nodeIds: string[];
  nodeCount: number;
  interactionReady: boolean;
  getNodeId: (index: number) => string;
  getNodeIndexById: (id: string) => number | undefined;
  getNodeLabel: (index: number) => string;
  getNodeEntityType: (index: number) => string;
  nodeIndexById: Map<string, number>;
  nodePositions: Float32Array;
  nodeRadii: Float32Array;
  /** Connections per node. Kept apart from ``nodeRadii`` because radius
   *  follows whichever metric the graph is SIZED by, which the operator
   *  chooses; label priority ranks on connectivity regardless.
   *
   *  Width varies: the packed path hands over the artifact's own array, which
   *  is narrowed to the smallest type that holds the graph's maximum. */
  nodeDegree: UnsignedMetricArray;
  nodeFillColors: Uint8ClampedArray;
  nodeLineColors: Uint8ClampedArray;
  nodeLineWidths: Float32Array;
  edgeSourcePositions: Float32Array;
  edgeTargetPositions: Float32Array;
  edgeSourceNodeIndices: Int32Array;
  edgeTargetNodeIndices: Int32Array;
  edgeColors: Uint8ClampedArray;
  edgeWidths: Float32Array;
  labels: GraphLabelDatum[];
  bounds: { minX: number; minY: number; maxX: number; maxY: number };
  spacing: GpuNetworkScene["spacing"];
  edgeStats: {
    total: number;
    rendered: number;
    hiddenByLod: number;
    hiddenByFilter: number;
  };
  nodeStats: { total: number; visible: number; hiddenByFilter: number };
}

export function findNodeIndicesById(
  scene: BinaryGpuScene,
  ids: readonly string[],
): Map<string, number> {
  if (ids.length === 0) return new Map();
  const lookup = new Map<string, number>();
  for (const id of ids) {
    const index = scene.getNodeIndexById(id);
    if (index !== undefined) lookup.set(id, index);
  }
  return lookup;
}

export function buildBinaryGpuScene({
  nodes,
  edges,
  highlightedPath,
  highlightedNodeIds = [],
  selectedNodeId,
  selectedNodeLabel,
  interactionNodeIds = [],
  hiddenIds,
  spotlightKeys,
  asOfEpochSeconds = null,
  includeAllLabels,
  edgeLodLimit,
  spacingScale,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  highlightedPath: string[];
  highlightedNodeIds?: string[];
  selectedNodeId: string | null;
  selectedNodeLabel?: string | null;
  interactionNodeIds?: readonly string[];
  hiddenIds?: ReadonlySet<string>;
  spotlightKeys?: ReadonlySet<string>;
  asOfEpochSeconds?: number | null;
  includeAllLabels: boolean;
  edgeLodLimit?: number | null;
  spacingScale?: number;
}): BinaryGpuScene {
  const scale = clampGpuGraphSpacingScale(spacingScale);
  const highlightSet = new Set(highlightedPath);
  const nodeHighlightSet = new Set(highlightedNodeIds);
  const interactionNodeSet = new Set(interactionNodeIds);
  const highlightedEdges = highlightedPathEdgeKeys(highlightedPath);
  const nodeIds: string[] = [];
  let nodeIndexById: Map<string, number> | null = null;
  const getNodeIndexById = (id: string): number | undefined => {
    if (!nodeIndexById) {
      nodeIndexById = new Map<string, number>();
      for (let index = 0; index < nodeIds.length; index += 1) {
        nodeIndexById.set(nodeIds[index], index);
      }
    }
    return nodeIndexById.get(id);
  };

  let rawMinX = Number.POSITIVE_INFINITY;
  let rawMinY = Number.POSITIVE_INFINITY;
  let rawMaxX = Number.NEGATIVE_INFINITY;
  let rawMaxY = Number.NEGATIVE_INFINITY;

  nodes.forEach((node) => {
    const id = String(node.id);
    nodeIds.push(id);
    if (hiddenIds?.has(id)) return;
    const position = nodeGpuPosition(node);
    if (!position) return;
    rawMinX = Math.min(rawMinX, position[0]);
    rawMinY = Math.min(rawMinY, position[1]);
    rawMaxX = Math.max(rawMaxX, position[0]);
    rawMaxY = Math.max(rawMaxY, position[1]);
  });

  const hasPositionedNodes = Number.isFinite(rawMinX);
  const spacingCenter: [number, number] = hasPositionedNodes
    ? [(rawMinX + rawMaxX) / 2, (rawMinY + rawMaxY) / 2]
    : [0, 0];

  const nodePositions = new Float32Array(nodes.length * 3);
  const nodeRadii = new Float32Array(nodes.length);
  const nodeFillColors = new Uint8ClampedArray(nodes.length * 4);
  const nodeLineColors = new Uint8ClampedArray(nodes.length * 4);
  const nodeLineWidths = new Float32Array(nodes.length);
  // Rank is attached after the edge pass below, which is where degree is
  // counted, so the datum is incomplete until then.
  const labelCandidates: Array<{
    datum: Omit<GraphLabelDatum, "rank">;
    radius: number;
    priority: boolean;
  }> = [];
  const parsedColorCache = new Map<string, [number, number, number, number]>();
  const includeBaseLabels = includeAllLabels && nodes.length <= MAX_ALL_LABELS;
  const includePriorityLabels =
    selectedNodeId !== null ||
    highlightSet.size > 0 ||
    nodeHighlightSet.size > 0;

  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  let visibleNodeCount = 0;

  nodes.forEach((node, index) => {
    const id = nodeIds[index];
    const rawPosition = nodeGpuPosition(node) ?? [0, 0];
    const position = scaleGpuGraphPosition(rawPosition, spacingCenter, scale);
    const positionOffset = index * 3;
    nodePositions[positionOffset] = position[0];
    nodePositions[positionOffset + 1] = position[1];
    nodePositions[positionOffset + 2] = 0;

    const hidden = hiddenIds?.has(id) ?? false;
    if (!hidden) {
      visibleNodeCount += 1;
      minX = Math.min(minX, position[0]);
      minY = Math.min(minY, position[1]);
      maxX = Math.max(maxX, position[0]);
      maxY = Math.max(maxY, position[1]);
    }

    const dim =
      id !== selectedNodeId &&
      (selectedNodeId !== null ||
        (!!spotlightKeys &&
          spotlightKeys.size > 0 &&
          !!node.entity_type &&
          !spotlightKeys.has(node.entity_type)));
    const radius = hidden ? 0 : Math.sqrt(node.val ?? 4) * 2;
    nodeRadii[index] = radius;

    const colorKey = node.color ?? "";
    let baseFill = parsedColorCache.get(colorKey);
    if (!baseFill) {
      baseFill = parseCssColor(node.color, DEFAULT_NODE_COLOR);
      parsedColorCache.set(colorKey, baseFill);
    }
    const fill = hidden
      ? TRANSPARENT
      : id === selectedNodeId
        ? SELECTED_NODE_COLOR
        : dim
          ? dimColor(baseFill, 0.15)
          : baseFill;
    colorToBuffer(nodeFillColors, index * 4, fill);

    const inPath = highlightSet.has(id);
    const inNodeHighlight = nodeHighlightSet.has(id);
    // Non-highlighted nodes get a thin dark rim so overlapping dots in dense
    // clusters stay individually readable (dimmed rim on dimmed nodes).
    const lineColor = hidden
      ? TRANSPARENT
      : inPath || inNodeHighlight
        ? PATH_COLOR
        : dim
          ? DIM_NODE_RIM_COLOR
          : NODE_RIM_COLOR;
    colorToBuffer(nodeLineColors, index * 4, lineColor);
    nodeLineWidths[index] = inNodeHighlight
      ? 2
      : inPath
        ? 1.5
        : NODE_RIM_WIDTH_PX;

    const priorityLabel =
      includePriorityLabels &&
      (id === selectedNodeId ||
        highlightSet.has(id) ||
        nodeHighlightSet.has(id));
    if (includeBaseLabels || priorityLabel) {
      const label = displayNodeLabel(
        id === selectedNodeId && selectedNodeLabel
          ? selectedNodeLabel
          : node.label,
        id,
      );
      if (!label) return;
      const labelColor = hidden
        ? TRANSPARENT
        : id === selectedNodeId
          ? SELECTED_NODE_COLOR
          : dim
            ? dimColor(DEFAULT_LABEL_COLOR, selectedNodeId !== null ? 0.15 : 0.3)
            : DEFAULT_LABEL_COLOR;
      labelCandidates.push({
        datum: {
          id,
          label,
          color: labelColor,
          ...nodeLabelAnchor(position[0], position[1], radius),
        },
        radius,
        priority: priorityLabel,
      });
    }
  });

  const sampleStride = edgeSampleStride(edges.length, edgeLodLimit);

  const renderedEdges: Array<{
    sourceIndex: number;
    targetIndex: number;
    color: [number, number, number, number];
    width: number;
  }> = [];
  let hiddenByLod = 0;
  let hiddenByFilter = 0;
  // Connection count per node, used to rank which names survive an overlap.
  // Counted over every edge whose endpoints resolve, not only the rendered
  // ones: a hub stays a hub when an edge filter hides some of its links, and
  // ranking on the filtered count would rename nodes as filters move.
  const nodeDegree = new Uint32Array(nodeIds.length);
  edges.forEach((edge, index) => {
    const source = graphEndpointId(edge.source);
    const target = graphEndpointId(edge.target);
    const sourceIndex =
      typeof edge.source_index === "number"
        ? edge.source_index
        : getNodeIndexById(source);
    const targetIndex =
      typeof edge.target_index === "number"
        ? edge.target_index
        : getNodeIndexById(target);
    if (sourceIndex == null || targetIndex == null) return;
    nodeDegree[sourceIndex] += 1;
    nodeDegree[targetIndex] += 1;
    if (hiddenIds?.has(source) || hiddenIds?.has(target)) {
      hiddenByFilter += 1;
      return;
    }

    const inHighlightedPath = isHighlightedPathEdge(highlightedEdges, edge);
    const inHighlightedNodeEdge =
      nodeHighlightSet.has(source) && nodeHighlightSet.has(target);
    const incidentToSelected =
      selectedNodeId !== null &&
      (source === selectedNodeId || target === selectedNodeId);
    const incidentToInteraction =
      interactionNodeSet.has(source) || interactionNodeSet.has(target);
    const lodProtected =
      inHighlightedPath ||
      inHighlightedNodeEdge ||
      incidentToSelected ||
      incidentToInteraction;
    if (!lodProtected && (sampleStride === 0 || index % sampleStride !== 0)) {
      hiddenByLod += 1;
      return;
    }

    const sourceNode = nodes[sourceIndex];
    const targetNode = nodes[targetIndex];
    const sourceDim =
      !!spotlightKeys &&
      spotlightKeys.size > 0 &&
      !!sourceNode.entity_type &&
      !spotlightKeys.has(sourceNode.entity_type);
    const targetDim =
      !!spotlightKeys &&
      spotlightKeys.size > 0 &&
      !!targetNode.entity_type &&
      !spotlightKeys.has(targetNode.entity_type);

    // Tint each edge with its source node's fill hue at low alpha so cluster
    // structure reads as colored flows instead of a white blowout at hubs.
    const sourceColorOffset = sourceIndex * 4;
    renderedEdges.push({
      sourceIndex,
      targetIndex,
      color:
        inHighlightedPath || inHighlightedNodeEdge
          ? PATH_COLOR
          : edgeTint(
              nodeFillColors[sourceColorOffset],
              nodeFillColors[sourceColorOffset + 1],
              nodeFillColors[sourceColorOffset + 2],
              selectedNodeId !== null ||
                sourceDim ||
                targetDim ||
                highlightedEdges.size > 0 ||
                (asOfEpochSeconds != null &&
                  outsideValidWindow(
                    edge.valid_from,
                    edge.valid_to,
                    asOfEpochSeconds,
                  ))
                ? DIM_EDGE_TINT_ALPHA
                : EDGE_TINT_ALPHA,
            ),
      width:
        inHighlightedPath || inHighlightedNodeEdge
          ? PATH_EDGE_WIDTH_PX
          : EDGE_WIDTH_PX,
    });
  });

  // Labels are finalised here, after the edge pass, because ranking them needs
  // the degree it counts. Selection and highlight labels are pinned and always
  // render; ambient ones are capped to the best-CONNECTED nodes.
  //
  // Connectivity and not drawn size, and the budget has to agree with the
  // declutter that runs downstream: a budget picked on size feeding a filter
  // resolved on degree would fight, cutting the best-connected names before
  // the filter ever saw them.
  const degreeOfLabel = (datum: { id: string }) =>
    nodeDegree[getNodeIndexById(datum.id) ?? -1] ?? 0;
  const ranked = labelCandidates.map((candidate) => ({
    ...candidate,
    degree: degreeOfLabel(candidate.datum),
  }));
  // Pinned labels skip the overlap test, so this set is bounded exactly like
  // the interaction set is. The highlight commands set highlightedNodeIds
  // from arbitrary entity-id lists, so "selection and highlights always
  // render" was an unbounded licence to draw every one of them through
  // everything else -- the smear, reintroduced by the one tier that cannot be
  // filtered. Best-connected first, so which names survive does not depend on
  // the order the ids arrived in.
  const priorityRanked = ranked.filter((candidate) => candidate.priority);
  if (priorityRanked.length > PINNED_LABEL_BUDGET) {
    priorityRanked.sort((a, b) =>
      Number(b.datum.id === selectedNodeId) - Number(a.datum.id === selectedNodeId) || b.degree - a.degree || b.radius - a.radius,
    );
    priorityRanked.length = PINNED_LABEL_BUDGET;
  }
  const priorityLabels = priorityRanked.map((candidate) => ({
    ...candidate.datum,
    rank: {
      tier: "pinned" as const,
      degree: candidate.degree,
      radius: candidate.radius,
    },
  }));
  const ambientCandidates = ranked.filter((candidate) => !candidate.priority);
  if (ambientCandidates.length > AMBIENT_LABEL_BUDGET) {
    ambientCandidates.sort((a, b) => b.degree - a.degree || b.radius - a.radius);
    ambientCandidates.length = AMBIENT_LABEL_BUDGET;
  }
  const labels: GraphLabelDatum[] = [
    ...priorityLabels,
    ...ambientCandidates.map((candidate) => ({
      ...candidate.datum,
      rank: {
        tier: "ambient" as const,
        degree: candidate.degree,
        radius: candidate.radius,
      },
    })),
  ];

  const edgeSourcePositions = new Float32Array(renderedEdges.length * 3);
  const edgeTargetPositions = new Float32Array(renderedEdges.length * 3);
  const edgeSourceNodeIndices = new Int32Array(renderedEdges.length);
  const edgeTargetNodeIndices = new Int32Array(renderedEdges.length);
  const edgeColors = new Uint8ClampedArray(renderedEdges.length * 4);
  const edgeWidths = new Float32Array(renderedEdges.length);
  renderedEdges.forEach((edge, index) => {
    const edgeOffset = index * 3;
    const sourceOffset = edge.sourceIndex * 3;
    const targetOffset = edge.targetIndex * 3;
    edgeSourcePositions[edgeOffset] = nodePositions[sourceOffset];
    edgeSourcePositions[edgeOffset + 1] = nodePositions[sourceOffset + 1];
    edgeSourcePositions[edgeOffset + 2] = 0;
    edgeTargetPositions[edgeOffset] = nodePositions[targetOffset];
    edgeTargetPositions[edgeOffset + 1] = nodePositions[targetOffset + 1];
    edgeTargetPositions[edgeOffset + 2] = 0;
    edgeSourceNodeIndices[index] = edge.sourceIndex;
    edgeTargetNodeIndices[index] = edge.targetIndex;
    colorToBuffer(edgeColors, index * 4, edge.color);
    edgeWidths[index] = edge.width;
  });

  if (nodes.length === 0 || !Number.isFinite(minX)) {
    minX = -1;
    minY = -1;
    maxX = 1;
    maxY = 1;
  }

  return {
    nodeIds,
    nodeCount: nodeIds.length,
    interactionReady: true,
    getNodeId: (index: number) => nodeIds[index] ?? String(index),
    getNodeIndexById: (id: string) => getNodeIndexById(id),
    getNodeLabel: (index: number) =>
      nodes[index]?.label ?? nodeIds[index] ?? String(index),
    getNodeEntityType: (index: number) => nodes[index]?.entity_type ?? "entity",
    nodeIndexById: nodeIndexById ?? new Map(),
    nodePositions,
    nodeRadii,
    nodeDegree,
    nodeFillColors,
    nodeLineColors,
    nodeLineWidths,
    edgeSourcePositions,
    edgeTargetPositions,
    edgeSourceNodeIndices,
    edgeTargetNodeIndices,
    edgeColors,
    edgeWidths,
    labels,
    bounds: { minX, minY, maxX, maxY },
    spacing: { scale, center: spacingCenter },
    edgeStats: {
      total: edges.length,
      rendered: renderedEdges.length,
      hiddenByLod,
      hiddenByFilter,
    },
    nodeStats: {
      total: nodes.length,
      visible: visibleNodeCount,
      hiddenByFilter: nodes.length - visibleNodeCount,
    },
  };
}
