import { edgeSampleStride } from "./edgeDrawBudget";
import { outsideValidWindow } from "./graph-types";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import {
  clampGpuGraphSpacingScale,
  DEFAULT_GPU_GRAPH_SPACING_SCALE,
} from "./network-gpu-scene";
import {
  gpuNodeRadius,
  packedNodeSizeSource,
} from "./network-visual-metrics";
import { buildNodeColorSource } from "./nodeColorSource";
import {
  COLOR_SELECTION_ENTITY_TYPE,
  DEFAULT_SIZE_METRIC,
  type ColorSelection,
  type GraphEdge,
  type SizeMetric,
} from "./types";
import {
  colorToBuffer,
  DIM_EDGE_TINT_ALPHA,
  DIM_NODE_RIM_COLOR,
  EDGE_TINT_ALPHA,
  EDGE_WIDTH_PX,
  edgeTint,
  NODE_RIM_COLOR,
  NODE_RIM_WIDTH_PX,
  OVERVIEW_EDGE_TINT_ALPHA,
  SELECTED_NODE_COLOR,
} from "@lodge-labs/gpu-graph";
import type { BinaryGpuScene } from "./binaryGpuScene";
import { compactVisibleNodePositions } from "./subsetCompaction";
import { graphEndpointId } from "./networkPathGraph";

// Cap the packed overview while keeping small graphs fully connected.
export const PACKED_OVERVIEW_EDGE_LIMIT = 5_000;

export interface BuildPackedBinaryGpuSceneArgs {
  graph: PackedNetworkBinaryGraph;
  supplementalEdges?: readonly GraphEdge[];
  selectedNodeId?: string | null;
  interactionNodeIds?: readonly string[];
  hiddenIds?: ReadonlySet<string>;
  spotlightKeys?: ReadonlySet<string>;
  edgeLodLimit?: number | null;
  suppressBaseEdges?: boolean;
  protectIncidentEdges?: boolean;
  dimBaseEdges?: boolean;
  spacingScale?: number;
  sizeMetric?: SizeMetric;
  /** What the nodes are coloured by. A property selection resolves against
   *  the artifact's packed value table; an artifact packed without it falls
   *  back to entity type rather than colouring every node as unset. */
  colorSelection?: ColorSelection;
  entityTypeColors?: ReadonlyMap<string, string>;
  minMentionCount?: number;
  positionOverrides?: ReadonlyMap<string, [number, number]>;
  /** Epoch seconds; edges whose valid window excludes this instant dim.
   *  Timeless edges (no bounds) always render at full strength. */
  asOfEpochSeconds?: number | null;
}

export function buildPackedBinaryGpuScene({
  graph,
  supplementalEdges = [],
  selectedNodeId = null,
  interactionNodeIds = [],
  hiddenIds,
  spotlightKeys,
  edgeLodLimit,
  suppressBaseEdges = false,
  protectIncidentEdges = false,
  dimBaseEdges = false,
  spacingScale = DEFAULT_GPU_GRAPH_SPACING_SCALE,
  sizeMetric = DEFAULT_SIZE_METRIC,
  colorSelection = COLOR_SELECTION_ENTITY_TYPE,
  entityTypeColors,
  minMentionCount = 1,
  positionOverrides,
  asOfEpochSeconds = null,
}: BuildPackedBinaryGpuSceneArgs): BinaryGpuScene {
  // Spacing scale is a force-layout affordance: it pushes a crowded layout
  // apart about its own centroid. Applied to lon/lat it would move every
  // facility off the place it actually is, so a geographic artifact renders at
  // its true coordinates whatever the relational chrome asks for. (The
  // geographic pane builds its own scene; this only defends the relational
  // builder against being handed a geographic artifact.)
  const scale =
    graph.coordinateSpace === "lnglat"
      ? 1
      : clampGpuGraphSpacingScale(spacingScale);
  const arrays = graph.arrays;
  const nodeCount = graph.nodeCount;
  const sizeSource = packedNodeSizeSource(graph, sizeMetric);
  const hasSpotlight = !!spotlightKeys && spotlightKeys.size > 0;
  const asOf = asOfEpochSeconds;
  const edgeValidFrom = arrays.edgeValidFrom;
  const edgeValidTo = arrays.edgeValidTo;
  const hasHiddenNodes = (hiddenIds?.size ?? 0) > 0;
  const mentionFloor = Math.max(1, Math.floor(minMentionCount || 1));
  const hasMentionFilter = mentionFloor > 1;
  const hasFilteredNodes = hasHiddenNodes || hasMentionFilter;
  const selectedNodeIndex = selectedNodeId
    ? graph.nodeIndexOf(selectedNodeId)
    : undefined;
  const interactionNodeIndices = new Set<number>();
  if (selectedNodeIndex !== undefined)
    interactionNodeIndices.add(selectedNodeIndex);
  for (const id of interactionNodeIds) {
    const index = graph.nodeIndexOf(id);
    if (index !== undefined) interactionNodeIndices.add(index);
  }

  let rawMinX = graph.bounds?.minX ?? Number.POSITIVE_INFINITY;
  let rawMinY = graph.bounds?.minY ?? Number.POSITIVE_INFINITY;
  let rawMaxX = graph.bounds?.maxX ?? Number.NEGATIVE_INFINITY;
  let rawMaxY = graph.bounds?.maxY ?? Number.NEGATIVE_INFINITY;
  if (!graph.bounds) {
    for (let index = 0; index < nodeCount; index += 1) {
      const x = arrays.nodeX[index] ?? 0;
      const y = arrays.nodeY[index] ?? 0;
      rawMinX = Math.min(rawMinX, x);
      rawMinY = Math.min(rawMinY, y);
      rawMaxX = Math.max(rawMaxX, x);
      rawMaxY = Math.max(rawMaxY, y);
    }
  }
  // The relational scale never stretches a sub-1 metric (pagerank) to the
  // full range; the map's scale does.
  const maxMetric = Math.max(1, sizeSource.max);
  const sizeValues = sizeSource.values;
  const uniformRadius = gpuNodeRadius(sizeSource.uniformValue, maxMetric);

  const hasPositionedNodes = Number.isFinite(rawMinX);
  const spacingCenter: [number, number] = hasPositionedNodes
    ? [(rawMinX + rawMaxX) / 2, (rawMinY + rawMaxY) / 2]
    : [0, 0];
  const centerX = spacingCenter[0];
  const centerY = spacingCenter[1];

  const nodePositions = new Float32Array(nodeCount * 3);
  const nodeRadii = new Float32Array(nodeCount);
  const nodeFillColors = new Uint8ClampedArray(nodeCount * 4);
  const nodeLineColors = new Uint8ClampedArray(nodeCount * 4);
  const nodeLineWidths = new Float32Array(nodeCount);
  const baseColorAt = buildNodeColorSource(graph, colorSelection, entityTypeColors).colorAt;

  let minX = hasFilteredNodes
    ? Number.POSITIVE_INFINITY
    : centerX + (rawMinX - centerX) * scale;
  let minY = hasFilteredNodes
    ? Number.POSITIVE_INFINITY
    : centerY + (rawMinY - centerY) * scale;
  let maxX = hasFilteredNodes
    ? Number.NEGATIVE_INFINITY
    : centerX + (rawMaxX - centerX) * scale;
  let maxY = hasFilteredNodes
    ? Number.NEGATIVE_INFINITY
    : centerY + (rawMaxY - centerY) * scale;
  let visibleNodeCount = 0;
  // An override on a node nobody can see says nothing about the view being
  // drawn; only one on a VISIBLE node is a placement worth protecting.
  let hasVisibleOverride = false;
  for (let index = 0; index < nodeCount; index += 1) {
    const needsNodeId =
      hasHiddenNodes ||
      selectedNodeIndex === index ||
      Boolean(positionOverrides?.size);
    const id = needsNodeId ? graph.nodeIdAt(index) : "";
    const hidden =
      (hasHiddenNodes ? (hiddenIds?.has(id) ?? false) : false) ||
      (hasMentionFilter
        ? (arrays.nodeMentionCount[index] ?? 0) < mentionFloor
        : false);
    const override = id ? positionOverrides?.get(id) : undefined;
    const rawX = override?.[0] ?? arrays.nodeX[index] ?? 0;
    const rawY = override?.[1] ?? arrays.nodeY[index] ?? 0;
    const x = centerX + (rawX - centerX) * scale;
    const y = centerY + (rawY - centerY) * scale;
    const positionOffset = index * 3;
    nodePositions[positionOffset] = x;
    nodePositions[positionOffset + 1] = y;
    nodePositions[positionOffset + 2] = 0;

    if (!hidden) {
      visibleNodeCount += 1;
      if (override) hasVisibleOverride = true;
      if (hasFilteredNodes) {
        minX = Math.min(minX, x);
        minY = Math.min(minY, y);
        maxX = Math.max(maxX, x);
        maxY = Math.max(maxY, y);
      }
    }

    const entityTypeCode = arrays.nodeEntityTypeCode[index] ?? 0;
    const dim =
      selectedNodeIndex !== index &&
      (selectedNodeId !== null ||
        (hasSpotlight &&
          !spotlightKeys?.has(graph.entityTypes[entityTypeCode] ?? "entity")));
    const radius = hidden
      ? 0
      : sizeValues
        ? gpuNodeRadius(sizeValues[index] ?? 0, maxMetric)
        : uniformRadius;
    nodeRadii[index] = radius;
    const baseFill = baseColorAt(index);
    const colorOffset = index * 4;
    if (hidden) {
      nodeFillColors[colorOffset] = 0;
      nodeFillColors[colorOffset + 1] = 0;
      nodeFillColors[colorOffset + 2] = 0;
      nodeFillColors[colorOffset + 3] = 0;
    } else if (selectedNodeIndex === index) {
      nodeFillColors[colorOffset] = SELECTED_NODE_COLOR[0];
      nodeFillColors[colorOffset + 1] = SELECTED_NODE_COLOR[1];
      nodeFillColors[colorOffset + 2] = SELECTED_NODE_COLOR[2];
      nodeFillColors[colorOffset + 3] = SELECTED_NODE_COLOR[3];
    } else {
      nodeFillColors[colorOffset] = baseFill[0];
      nodeFillColors[colorOffset + 1] = baseFill[1];
      nodeFillColors[colorOffset + 2] = baseFill[2];
      nodeFillColors[colorOffset + 3] = dim
        ? Math.round(baseFill[3] * 0.15)
        : baseFill[3];
    }
    if (!hidden) {
      // Thin dark rim so adjacent same-color nodes stay individually readable
      // in dense clusters. Dimmed nodes get a dimmed rim to stay recessive.
      colorToBuffer(
        nodeLineColors,
        colorOffset,
        dim ? DIM_NODE_RIM_COLOR : NODE_RIM_COLOR,
      );
      nodeLineWidths[index] = NODE_RIM_WIDTH_PX;
    }
  }

  const compactedBounds = compactVisibleNodePositions(
    nodePositions, nodeRadii, visibleNodeCount, hasVisibleOverride,
  );
  if (compactedBounds) ({ minX, minY, maxX, maxY } = compactedBounds);

  const edgeCount = graph.edgeCount;
  const hasEdgeLodLimit =
    edgeLodLimit !== null && edgeLodLimit !== undefined && edgeLodLimit >= 0;
  const activeEdgeLodLimit = hasEdgeLodLimit ? edgeLodLimit : null;
  let protectedIncidentEdgeCount = 0;
  if (
    protectIncidentEdges &&
    hasEdgeLodLimit &&
    interactionNodeIndices.size > 0
  ) {
    for (let index = 0; index < edgeCount; index += 1) {
      const sourceIndex = arrays.edgeSourceIndex[index] ?? -1;
      const targetIndex = arrays.edgeTargetIndex[index] ?? -1;
      if (
        interactionNodeIndices.has(sourceIndex) ||
        interactionNodeIndices.has(targetIndex)
      ) {
        protectedIncidentEdgeCount += 1;
      }
    }
  }
  const edgeCapacity = suppressBaseEdges
    ? 0
    : hasEdgeLodLimit
      ? Math.min(
          edgeCount,
          (activeEdgeLodLimit ?? 0) + protectedIncidentEdgeCount,
        )
      : edgeCount;
  const sampleStride = edgeSampleStride(edgeCount, edgeLodLimit);
  const useEvenOverviewEdgeSample = sampleStride > 1 && !protectIncidentEdges;
  const supplementalCapacity = graph.interactionReady
    ? supplementalEdges.length
    : 0;
  const totalEdgeCapacity = edgeCapacity + supplementalCapacity;
  const edgeSourcePositionsBuffer = new Float32Array(totalEdgeCapacity * 3);
  const edgeTargetPositionsBuffer = new Float32Array(totalEdgeCapacity * 3);
  const edgeSourceNodeIndicesBuffer = new Int32Array(totalEdgeCapacity);
  const edgeTargetNodeIndicesBuffer = new Int32Array(totalEdgeCapacity);
  const edgeColorsBuffer = new Uint8ClampedArray(totalEdgeCapacity * 4);
  const edgeWidthsBuffer = new Float32Array(totalEdgeCapacity);
  let hiddenByLod = 0;
  let hiddenByFilter = 0;
  let renderedEdgeCount = 0;
  if (suppressBaseEdges) hiddenByLod += edgeCount;
  for (let index = 0; index < edgeCount; index += 1) {
    if (suppressBaseEdges) break;
    const sourceIndex = arrays.edgeSourceIndex[index] ?? 0;
    const targetIndex = arrays.edgeTargetIndex[index] ?? 0;
    const incidentToInteraction =
      protectIncidentEdges &&
      (interactionNodeIndices.has(sourceIndex) ||
        interactionNodeIndices.has(targetIndex));
    if (!incidentToInteraction && (sampleStride === 0 || index % sampleStride !== 0)) {
      hiddenByLod += 1;
      continue;
    }
    if (renderedEdgeCount >= edgeCapacity) {
      hiddenByLod += 1;
      continue;
    }
    if (hasHiddenNodes || hasMentionFilter) {
      if (
        (hasHiddenNodes &&
          (hiddenIds?.has(graph.nodeIdAt(sourceIndex)) ||
            hiddenIds?.has(graph.nodeIdAt(targetIndex)))) ||
        (hasMentionFilter &&
          ((arrays.nodeMentionCount[sourceIndex] ?? 0) < mentionFloor ||
            (arrays.nodeMentionCount[targetIndex] ?? 0) < mentionFloor))
      ) {
        hiddenByFilter += 1;
        continue;
      }
    }
    let dim = false;
    if (hasSpotlight) {
      const sourceType =
        graph.entityTypes[arrays.nodeEntityTypeCode[sourceIndex] ?? 0] ??
        "entity";
      const targetType =
        graph.entityTypes[arrays.nodeEntityTypeCode[targetIndex] ?? 0] ??
        "entity";
      dim = !spotlightKeys?.has(sourceType) || !spotlightKeys.has(targetType);
    }
    if (!dim && asOf != null) {
      dim = outsideValidWindow(
        edgeValidFrom[index] ?? NaN,
        edgeValidTo[index] ?? NaN,
        asOf,
      );
    }
    const edgeOffset = renderedEdgeCount * 3;
    const sourceOffset = sourceIndex * 3;
    const targetOffset = targetIndex * 3;
    edgeSourcePositionsBuffer[edgeOffset] = nodePositions[sourceOffset];
    edgeSourcePositionsBuffer[edgeOffset + 1] = nodePositions[sourceOffset + 1];
    edgeSourcePositionsBuffer[edgeOffset + 2] = 0;
    edgeTargetPositionsBuffer[edgeOffset] = nodePositions[targetOffset];
    edgeTargetPositionsBuffer[edgeOffset + 1] = nodePositions[targetOffset + 1];
    edgeTargetPositionsBuffer[edgeOffset + 2] = 0;
    edgeSourceNodeIndicesBuffer[renderedEdgeCount] = sourceIndex;
    edgeTargetNodeIndicesBuffer[renderedEdgeCount] = targetIndex;
    const baseTint = baseColorAt(sourceIndex);
    colorToBuffer(
      edgeColorsBuffer,
      renderedEdgeCount * 4,
      edgeTint(
        baseTint[0],
        baseTint[1],
        baseTint[2],
        dim || dimBaseEdges
          ? DIM_EDGE_TINT_ALPHA
          : useEvenOverviewEdgeSample
            ? OVERVIEW_EDGE_TINT_ALPHA
            : EDGE_TINT_ALPHA,
      ),
    );
    edgeWidthsBuffer[renderedEdgeCount] = EDGE_WIDTH_PX;
    renderedEdgeCount += 1;
  }
  if (graph.interactionReady && supplementalEdges.length > 0) {
    const localEdgeLodLimit =
      activeEdgeLodLimit === null ? null : Math.max(activeEdgeLodLimit, 12_000);
    for (let index = 0; index < supplementalEdges.length; index += 1) {
      const edge = supplementalEdges[index];
      if (!edge) continue;
      const sourceId = graphEndpointId(edge.source);
      const targetId = graphEndpointId(edge.target);
      const sourceIndex = graph.nodeIndexOf(sourceId);
      const targetIndex = graph.nodeIndexOf(targetId);
      if (sourceIndex == null || targetIndex == null) continue;
      if (localEdgeLodLimit !== null && index >= localEdgeLodLimit) {
        hiddenByLod += 1;
        continue;
      }
      if (
        (hasHiddenNodes &&
          (hiddenIds?.has(sourceId) || hiddenIds?.has(targetId))) ||
        (hasMentionFilter &&
          ((arrays.nodeMentionCount[sourceIndex] ?? 0) < mentionFloor ||
            (arrays.nodeMentionCount[targetIndex] ?? 0) < mentionFloor))
      ) {
        hiddenByFilter += 1;
        continue;
      }
      let dim = false;
      if (hasSpotlight) {
        const sourceType =
          graph.entityTypes[arrays.nodeEntityTypeCode[sourceIndex] ?? 0] ??
          "entity";
        const targetType =
          graph.entityTypes[arrays.nodeEntityTypeCode[targetIndex] ?? 0] ??
          "entity";
        dim = !spotlightKeys?.has(sourceType) || !spotlightKeys.has(targetType);
      }
      const edgeOffset = renderedEdgeCount * 3;
      const sourceOffset = sourceIndex * 3;
      const targetOffset = targetIndex * 3;
      edgeSourcePositionsBuffer[edgeOffset] = nodePositions[sourceOffset];
      edgeSourcePositionsBuffer[edgeOffset + 1] =
        nodePositions[sourceOffset + 1];
      edgeSourcePositionsBuffer[edgeOffset + 2] = 0;
      edgeTargetPositionsBuffer[edgeOffset] = nodePositions[targetOffset];
      edgeTargetPositionsBuffer[edgeOffset + 1] =
        nodePositions[targetOffset + 1];
      edgeTargetPositionsBuffer[edgeOffset + 2] = 0;
      edgeSourceNodeIndicesBuffer[renderedEdgeCount] = sourceIndex;
      edgeTargetNodeIndicesBuffer[renderedEdgeCount] = targetIndex;
      const supplementalTint = baseColorAt(sourceIndex);
      colorToBuffer(
        edgeColorsBuffer,
        renderedEdgeCount * 4,
        edgeTint(
          supplementalTint[0],
          supplementalTint[1],
          supplementalTint[2],
          dim || dimBaseEdges ? DIM_EDGE_TINT_ALPHA : EDGE_TINT_ALPHA,
        ),
      );
      edgeWidthsBuffer[renderedEdgeCount] = EDGE_WIDTH_PX;
      renderedEdgeCount += 1;
    }
  }

  const edgeSourcePositions = edgeSourcePositionsBuffer.subarray(
    0,
    renderedEdgeCount * 3,
  );
  const edgeTargetPositions = edgeTargetPositionsBuffer.subarray(
    0,
    renderedEdgeCount * 3,
  );
  const edgeSourceNodeIndices = edgeSourceNodeIndicesBuffer.subarray(
    0,
    renderedEdgeCount,
  );
  const edgeTargetNodeIndices = edgeTargetNodeIndicesBuffer.subarray(
    0,
    renderedEdgeCount,
  );
  const edgeColors = edgeColorsBuffer.subarray(0, renderedEdgeCount * 4);
  const edgeWidths = edgeWidthsBuffer.subarray(0, renderedEdgeCount);

  if (nodeCount === 0 || !Number.isFinite(minX)) {
    minX = -1;
    minY = -1;
    maxX = 1;
    maxY = 1;
  }

  return {
    nodeIds: [],
    nodeCount,
    interactionReady: graph.interactionReady,
    getNodeId: graph.nodeIdAt,
    getNodeIndexById: graph.nodeIndexOf,
    getNodeLabel: graph.nodeLabelAt,
    getNodeEntityType: graph.entityTypeAt,
    nodeIndexById: new Map(),
    nodePositions,
    nodeRadii,
    // Straight off the packed artifact, unlike the non-packed path which has
    // to count edges: the server already carries degree per node.
    nodeDegree: arrays.nodeDegree,
    nodeFillColors,
    nodeLineColors,
    nodeLineWidths,
    edgeSourcePositions,
    edgeTargetPositions,
    edgeSourceNodeIndices,
    edgeTargetNodeIndices,
    edgeColors,
    edgeWidths,
    labels: [],
    bounds: { minX, minY, maxX, maxY },
    spacing: { scale, center: spacingCenter },
    edgeStats: {
      total: edgeCount + supplementalEdges.length,
      rendered: renderedEdgeCount,
      hiddenByLod,
      hiddenByFilter,
    },
    nodeStats: {
      total: nodeCount,
      visible: visibleNodeCount,
      hiddenByFilter: nodeCount - visibleNodeCount,
    },
  };
}
