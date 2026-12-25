import { useMemo } from "react";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import {
  edgeArrowWorldLength,
  type ViewportBounds,
} from "@lodge-labs/gpu-graph";
import {
  buildSupplementalEdgeLayerData,
  EMPTY_SUPPLEMENTAL_EDGE_LAYER_DATA,
} from "./binaryGpuSupplementalEdges";
import {
  buildBinaryGpuScene,
  EMPTY_GRAPH_EDGES,
  EMPTY_GRAPH_NODES,
  findNodeIndicesById,
} from "./binaryGpuScene";
import { buildPackedBinaryGpuScene } from "./binaryGpuPackedScene";
import {
  applyDrawBudget,
  pinnedIndicesForIds,
  sceneNodeRanks,
  selectDrawNodeIndices,
} from "./networkDrawBudget";
import type {
  ColorSelection,
  GraphEdge,
  GraphNode,
  SizeMetric,
} from "./types";

interface UseBinaryGpuSceneDataParams {
  nodes: GraphNode[];
  edges: GraphEdge[];
  binaryGraph?: PackedNetworkBinaryGraph | null;
  hiddenIds?: ReadonlySet<string>;
  spotlightKeys?: ReadonlySet<string>;
  /** Epoch seconds; edges valid outside this instant render dimmed. */
  asOfEpochSeconds?: number | null;
  selectedNodeId: string | null;
  selectedNodeLabel?: string | null;
  highlightedPath: string[];
  highlightedNodeIds: string[];
  selectedGroupNodeIds: string[];
  spacingScale?: number;
  sizeMetric?: SizeMetric;
  colorSelection?: ColorSelection;
  entityTypeColors?: ReadonlyMap<string, string>;
  minMentionCount?: number;
  committedPositionOverrides: Map<string, [number, number]>;
  edgeLodLimit: number | null;
  includeAllLabels: boolean;
  localEdgeDetailEnabled: boolean;
  baseEdgeLodLimit: number | null;
  supplementalViewportBounds: ViewportBounds | null;
  /** Debounced visible-world bounds driving the draw-time node budget: only
   *  the top-ranked nodes inside these bounds render. Null until the first
   *  view sync (then the budget applies graph-wide, i.e. the overview). */
  drawViewportBounds: ViewportBounds | null;
  /** Viewport pixel size, for the budget's screen-coverage cap. */
  drawViewportSize: { width: number; height: number };
}

export function useBinaryGpuSceneData(params: UseBinaryGpuSceneDataParams) {
  const {
    nodes,
    edges,
    binaryGraph,
    hiddenIds,
    spotlightKeys,
    asOfEpochSeconds = null,
    selectedNodeId,
    selectedNodeLabel,
    highlightedPath,
    highlightedNodeIds,
    selectedGroupNodeIds,
    spacingScale,
    sizeMetric,
    colorSelection,
    entityTypeColors,
    minMentionCount,
    committedPositionOverrides,
    edgeLodLimit,
    includeAllLabels,
    localEdgeDetailEnabled,
    baseEdgeLodLimit,
    supplementalViewportBounds,
    drawViewportBounds,
    drawViewportSize,
  } = params;

  const rawInteractionNodeIds = useMemo(() => {
    const ids = new Set<string>();
    if (selectedNodeId) ids.add(selectedNodeId);
    for (const id of highlightedNodeIds) ids.add(id);
    for (const id of highlightedPath) ids.add(id);
    for (const id of selectedGroupNodeIds) ids.add(id);
    return [...ids];
  }, [
    highlightedNodeIds,
    highlightedPath,
    selectedGroupNodeIds,
    selectedNodeId,
  ]);
  const sceneInputNodes = binaryGraph ? EMPTY_GRAPH_NODES : nodes;
  const sceneInputEdges = binaryGraph ? EMPTY_GRAPH_EDGES : edges;
  const fullScene = useMemo(() => {
    if (binaryGraph) {
      return buildPackedBinaryGpuScene({
        graph: binaryGraph,
        asOfEpochSeconds,
        selectedNodeId,
        interactionNodeIds: rawInteractionNodeIds,
        hiddenIds,
        spotlightKeys,
        edgeLodLimit: baseEdgeLodLimit,
        suppressBaseEdges: false,
        protectIncidentEdges: rawInteractionNodeIds.length > 0,
        dimBaseEdges: selectedNodeId !== null || highlightedPath.length > 1,
        spacingScale,
        sizeMetric,
        colorSelection,
        entityTypeColors,
        minMentionCount,
        positionOverrides: committedPositionOverrides,
      });
    }
    return buildBinaryGpuScene({
      nodes: sceneInputNodes,
      edges: sceneInputEdges,
      asOfEpochSeconds,
      highlightedPath: [],
      highlightedNodeIds: [],
      selectedNodeId,
      selectedNodeLabel,
      interactionNodeIds: rawInteractionNodeIds,
      hiddenIds,
      spotlightKeys,
      includeAllLabels,
      edgeLodLimit,
      spacingScale,
    });
  }, [
    binaryGraph,
    colorSelection,
    entityTypeColors,
    minMentionCount,
    sceneInputNodes,
    sceneInputEdges,
    committedPositionOverrides,
    rawInteractionNodeIds,
    selectedNodeId,
    selectedNodeLabel,
    hiddenIds,
    spotlightKeys,
    asOfEpochSeconds,
    includeAllLabels,
    edgeLodLimit,
    baseEdgeLodLimit,
    highlightedPath.length,
    spacingScale,
    sizeMetric,
  ]);
  // Draw-time viewport budget (semantic zoom): only the top-ranked nodes in
  // the visible bounds render, so the screen is never flooded no matter how
  // many nodes are loaded. Small graphs pass through untouched.
  const scene = useMemo(() => {
    const selection = selectDrawNodeIndices(
      fullScene,
      sceneNodeRanks(sceneInputNodes, binaryGraph ?? null, fullScene.nodeCount),
      drawViewportBounds,
      pinnedIndicesForIds(fullScene, rawInteractionNodeIds),
      undefined,
      drawViewportSize,
    );
    return selection ? applyDrawBudget(fullScene, selection) : fullScene;
  }, [
    fullScene,
    sceneInputNodes,
    binaryGraph,
    drawViewportBounds,
    drawViewportSize,
    rawInteractionNodeIds,
  ]);
  // One stable world-space arrow length for the whole graph, so directed-edge
  // arrowheads stay a single size across the base and viewport-local layers and
  // scale with zoom in lockstep with the world-sized nodes.
  const sceneEdgeArrowLen = useMemo(
    () =>
      edgeArrowWorldLength(
        scene.edgeSourcePositions,
        scene.edgeTargetPositions,
        scene.edgeWidths.length,
        scene.nodeRadii,
      ),
    [scene],
  );
  const supplementalEdgeData = useMemo(
    () =>
      buildSupplementalEdgeLayerData({
        asOfEpochSeconds,
        scene,
        nodes,
        edges: binaryGraph ? edges : [],
        bounds: supplementalViewportBounds,
        edgeLodLimit,
        hiddenIds,
        spotlightKeys,
        dimEdges: selectedNodeId !== null || highlightedPath.length > 1,
      }),
    [
      asOfEpochSeconds,
      binaryGraph,
      nodes,
      edges,
      edgeLodLimit,
      hiddenIds,
      highlightedPath.length,
      selectedNodeId,
      scene,
      spotlightKeys,
      supplementalViewportBounds,
    ],
  );
  const activeSupplementalEdgeData = localEdgeDetailEnabled
    ? supplementalEdgeData
    : EMPTY_SUPPLEMENTAL_EDGE_LAYER_DATA;
  const hideBaseEdgeLayer = activeSupplementalEdgeData.rendered > 0;
  const displayedBaseEdgeCount = hideBaseEdgeLayer
    ? 0
    : scene.edgeStats.rendered;
  const interactionIndexById = useMemo(() => {
    if (rawInteractionNodeIds.length === 0) return new Map<string, number>();
    return findNodeIndicesById(scene, rawInteractionNodeIds);
  }, [rawInteractionNodeIds, scene]);
  const interactionNodeIds = useMemo(
    () => rawInteractionNodeIds.filter((id) => interactionIndexById.has(id)),
    [interactionIndexById, rawInteractionNodeIds],
  );
  const ringOverlayNodeIds = useMemo(() => {
    const selectedGroupSet = new Set(selectedGroupNodeIds);
    return interactionNodeIds.filter(
      (id) => id !== selectedNodeId && !selectedGroupSet.has(id),
    );
  }, [interactionNodeIds, selectedGroupNodeIds, selectedNodeId]);

  return {
    rawInteractionNodeIds,
    scene,
    sceneEdgeArrowLen,
    supplementalEdgeData,
    activeSupplementalEdgeData,
    hideBaseEdgeLayer,
    displayedBaseEdgeCount,
    interactionIndexById,
    interactionNodeIds,
    ringOverlayNodeIds,
  };
}
