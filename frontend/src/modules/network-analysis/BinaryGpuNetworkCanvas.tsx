import type { Deck, OrthographicView, Layer } from "@deck.gl/core";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLatest } from "@/hooks/useLatest";
import { NetworkWebglUnavailable } from "./NetworkWebglUnavailable";
import {
  isWebglAvailable,
  shouldFitView,
  sameIdSet,
  DEFAULT_VIEW_STATE,
  fitSceneViewState,
  INITIAL_RENDER_ZOOM,
  pointsToSvgPath,
  renderViewStateForViewport,
  quantizeLabelZoom,
  type FitViewRecord,
  type RenderViewState,
  type Size,
  type ViewState,
  type ViewportBounds,
  type ViewportChange,
} from "@lodge-labs/gpu-graph";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import {
  DEFAULT_GPU_GRAPH_SPACING_SCALE,
  nodeGpuPosition,
} from "./network-gpu-scene";
import {
  COLOR_SELECTION_ENTITY_TYPE,
  DEFAULT_SIZE_METRIC,
  type ColorSelection,
  type GraphEdge,
  type GraphNode,
  type NetworkCanvasGroupAction,
  type SizeMetric,
} from "./types";
import { PACKED_OVERVIEW_EDGE_LIMIT } from "./binaryGpuPackedScene";
import { useBinaryGpuSceneData } from "./useBinaryGpuSceneData";
import { useBinaryGpuCanvasEffects } from "./useBinaryGpuCanvasEffects";
import { useBinaryGpuLookups } from "./useBinaryGpuLookups";
import { useBinaryGpuLabels } from "./useBinaryGpuLabels";
import { useBinaryGpuWorldPositions } from "./useBinaryGpuWorldPositions";
import { useBinaryGpuViewSync } from "./useBinaryGpuViewSync";
import { useBinaryGpuPointerInteractions } from "./useBinaryGpuPointerInteractions";
import { useBinaryGpuDeckLifecycle } from "./useBinaryGpuDeckLifecycle";
import type {
  DragState,
  LassoState,
  SelectionChrome,
} from "./binary-gpu-canvas-types";
import { BinaryGpuSelectionChrome } from "./BinaryGpuSelectionChrome";

interface BinaryGpuNetworkCanvasProps {
  showLabels: boolean;
  nodes: GraphNode[];
  edges: GraphEdge[];
  binaryGraph?: PackedNetworkBinaryGraph | null;
  sizeMetric?: SizeMetric;
  colorSelection?: ColorSelection;
  entityTypeColors?: ReadonlyMap<string, string>;
  minMentionCount?: number;
  highlightedPath: string[];
  highlightedNodeIds?: string[];
  selectedGroupNodeIds?: string[];
  lassoMode?: boolean;
  groupAction?: NetworkCanvasGroupAction | null;
  selectedNodeId: string | null;
  selectedNodeLabel?: string | null;
  onNodeClick: (nodeId: string) => void;
  onNodeRightClick: (nodeId: string, event: MouseEvent) => void;
  onBackgroundClick: () => void;
  onGroupSelectionChange?: (nodeIds: string[]) => void;
  focusNodeId?: string | null;
  hiddenIds?: ReadonlySet<string>;
  spotlightKeys?: ReadonlySet<string>;
  asOfEpochSeconds?: number | null;
  spacingScale?: number;
  /** Fires (debounced) when the visible bounds change, for viewport-streamed
   *  windowing. Bounds are in projection coordinates (identity spacing). */
  onViewportChange?: (change: ViewportChange) => void;
  onLayoutDirtyChange?: (dirty: boolean) => void;
  onNodePositionsCommit?: (
    before: Array<{ nodeId: string; position: [number, number] }>,
    after: Array<{ nodeId: string; position: [number, number] }>,
  ) => void;
  onRenderStatsChange?: (stats: NetworkRenderStats) => void;
  /** Auto-fit the camera only when this changes (a real reload), NOT on every
   *  ``nodes`` change. Viewport-streamed loads swap the node set while keeping
   *  the same token, so panning/zooming never yanks the camera back to fit. */
  fitToken?: number;
}

export interface NetworkRenderStats {
  loadedNodes: number;
  visibleNodes: number;
  loadedEdges: number;
  renderedEdges: number;
  hiddenNodesByFilter: number;
  hiddenEdgesByFilter: number;
  hiddenEdgesByLod: number;
}

export function BinaryGpuNetworkCanvas({
  nodes,
  edges,
  binaryGraph,
  sizeMetric = DEFAULT_SIZE_METRIC,
  colorSelection = COLOR_SELECTION_ENTITY_TYPE,
  entityTypeColors,
  minMentionCount = 1,
  highlightedPath,
  highlightedNodeIds = [],
  selectedGroupNodeIds = [],
  lassoMode = false,
  groupAction = null,
  selectedNodeId,
  selectedNodeLabel,
  onNodeClick,
  onNodeRightClick,
  onBackgroundClick,
  onGroupSelectionChange,
  focusNodeId,
  hiddenIds,
  spotlightKeys,
  asOfEpochSeconds = null,
  spacingScale = DEFAULT_GPU_GRAPH_SPACING_SCALE,
  onViewportChange,
  onLayoutDirtyChange,
  onNodePositionsCommit,
  onRenderStatsChange,
  fitToken = 0,
  showLabels,
}: BinaryGpuNetworkCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const deckRef = useRef<Deck<OrthographicView> | null>(null);
  const viewStateRef = useRef<ViewState>(DEFAULT_VIEW_STATE);
  const [webglAvailable, setWebglAvailable] =
    useState<boolean>(isWebglAvailable);
  const webglAvailableRef = useLatest(webglAvailable);
  const [size, setSize] = useState<Size>({ width: 1, height: 1 });
  const [renderViewState, setRenderViewState] = useState<RenderViewState>(() =>
    renderViewStateForViewport(INITIAL_RENDER_ZOOM, null, null),
  );
  const [viewStateSnapshot, setViewStateSnapshot] =
    useState<ViewState>(DEFAULT_VIEW_STATE);
  // The camera zoom the label declutter measures at. Its own state, because
  // ``viewStateSnapshot`` deliberately does not track the camera -- it updates
  // only on a forced snapshot or while selection chrome is up. Quantized on
  // the way in, so this re-renders on an eighth-step and not on every frame.
  const [labelZoom, setLabelZoom] = useState(
    () => quantizeLabelZoom(DEFAULT_VIEW_STATE.zoom),
  );
  const [lassoState, setLassoState] = useState<LassoState | null>(null);
  const [selectionChrome, setSelectionChrome] =
    useState<SelectionChrome | null>(null);
  const [supplementalViewportBounds, setSupplementalViewportBounds] =
    useState<ViewportBounds | null>(null);
  const [viewportLabelBounds, setViewportLabelBounds] =
    useState<ViewportBounds | null>(null);
  const [drawViewportBounds, setDrawViewportBounds] =
    useState<ViewportBounds | null>(null);
  const lastFitRef = useRef<FitViewRecord | null>(null);
  const draggingNodeRef = useRef<DragState | null>(null);
  const backgroundDragRef = useRef<{
    pointerId: number;
    startScreen: [number, number];
    lastScreen: [number, number];
  } | null>(null);
  const lastLargeDragEndAtRef = useRef(0);
  const lastRecoveredClickAtRef = useRef(0);
  const baseLayersRef = useRef<Layer[]>([]);
  const appliedFocusNodeIdRef = useRef<string | null>(null);
  const baselinePositionsRef = useRef<{
    nodes: GraphNode[];
    positions: Map<string, [number, number]>;
  } | null>(null);
  const [committedPositionOverrides, setCommittedPositionOverrides] = useState<
    Map<string, [number, number]>
  >(() => new Map());

  const onNodeClickRef = useLatest(onNodeClick);
  const onNodeRightClickRef = useLatest(onNodeRightClick);
  const onBackgroundClickRef = useLatest(onBackgroundClick);
  const onGroupSelectionChangeRef = useLatest(onGroupSelectionChange);
  const onNodePositionsCommitRef = useLatest(onNodePositionsCommit);
  const selectedGroupNodeIdsRef = useLatest(selectedGroupNodeIds);
  const lassoStateRef = useLatest(lassoState);
  const activeSelectionChrome = useMemo(
    () =>
      selectionChrome &&
      sameIdSet(selectedGroupNodeIds, selectionChrome.selectedIds)
        ? selectionChrome
        : null,
    [selectedGroupNodeIds, selectionChrome],
  );
  const selectionChromeRef = useLatest(activeSelectionChrome);
  const lassoModeRef = useLatest(lassoMode);
  const lassoActive = lassoMode || lassoState !== null;
  const handleWebglRetry = useCallback(() => {
    setWebglAvailable(isWebglAvailable());
  }, []);
  const edgeLodLimit = renderViewState.edgeLodLimit;
  const includeAllLabels = renderViewState.includeAllLabels;
  const localEdgeDetailEnabled = renderViewState.localEdgeDetailEnabled;
  const overviewEdgeLodLimit =
    binaryGraph && !localEdgeDetailEnabled && edgeLodLimit !== null
      ? Math.min(edgeLodLimit, PACKED_OVERVIEW_EDGE_LIMIT)
      : edgeLodLimit;
  const baseEdgeLodLimit =
    binaryGraph && edgeLodLimit !== null
      ? Math.min(edgeLodLimit, PACKED_OVERVIEW_EDGE_LIMIT)
      : overviewEdgeLodLimit;

  const {
    scene,
    sceneEdgeArrowLen,
    activeSupplementalEdgeData,
    hideBaseEdgeLayer,
    displayedBaseEdgeCount,
    interactionIndexById,
    interactionNodeIds,
    ringOverlayNodeIds,
  } = useBinaryGpuSceneData({
    asOfEpochSeconds,
    nodes,
    edges,
    binaryGraph,
    hiddenIds,
    spotlightKeys,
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
    drawViewportSize: size,
  });
  const sceneRef = useLatest(scene);
  const sceneEdgeArrowLenRef = useLatest(sceneEdgeArrowLen);
  const { getNodeIndexById, getIncidentEdgeIndices, getGraphNodeById } =
    useBinaryGpuLookups({ scene, nodes });
  const { labelData, labelsForNodePositions } = useBinaryGpuLabels({
    scene,
    nodes,
    size,
    hiddenIds,
    highlightedPath,
    highlightedNodeIds,
    selectedGroupNodeIds,
    selectedNodeId,
    selectedNodeLabel,
    interactionIndexById,
    interactionNodeIds,
    viewportLabelBounds,
    showLabels,
    // Quantized, so a wheel gesture does not re-upload the label glyphs on
    // every frame. See ``quantizeLabelZoom`` for why it is the step it is.
    zoom: labelZoom,
    getNodeIndexById,
  });

  const { applyWorldUpdates, resetAllWorldPositions, scheduleSceneRefresh } =
    useBinaryGpuWorldPositions({
      scene,
      sceneRef,
      sceneEdgeArrowLenRef,
      deckRef,
      baseLayersRef,
      getGraphNodeById,
      labelsForNodePositions,
      onLayoutDirtyChange,
      setCommittedPositionOverrides,
    });

  useEffect(() => {
    const current = baselinePositionsRef.current;
    if (current?.nodes === nodes) return;
    const positions = new Map<string, [number, number]>();
    for (const node of nodes) {
      const position = nodeGpuPosition(node);
      if (!position) continue;
      positions.set(String(node.id), [position[0], position[1]]);
    }
    baselinePositionsRef.current = { nodes, positions };
  }, [nodes]);

  useBinaryGpuCanvasEffects({
    scene,
    activeSupplementalEdgeData,
    onRenderStatsChange,
    groupAction,
    sceneRef,
    getNodeIndexById,
    applyWorldUpdates,
    resetAllWorldPositions,
    baselinePositionsRef,
    containerRef,
    setSize,
    setLassoState,
    onGroupSelectionChangeRef,
    onBackgroundClickRef,
  });

  const {
    syncViewDerivedState,
    applyViewState,
    handleViewStateChange,
    getCursor,
    controllerOptions,
  } = useBinaryGpuViewSync({
    size,
    sceneRef,
    selectionChromeRef,
    lassoActive,
    draggingNodeRef,
    lassoStateRef,
    lassoModeRef,
    deckRef,
    viewStateRef,
    onViewportChange,
    setRenderViewState,
    setSupplementalViewportBounds,
    setViewStateSnapshot,
    setLabelZoom,
    setViewportLabelBounds,
    setDrawViewportBounds,
  });

  useEffect(() => {
    const viewState = viewStateRef.current;
    syncViewDerivedState(viewState, size);
  }, [scene.bounds, size, syncViewDerivedState]);

  useEffect(() => {
    // Fit on a real (re)load (fitToken change) or once the canvas first gets a
    // real size, NOT on every node-set swap -- viewport streaming changes
    // ``nodes`` constantly and must not recenter. ``scene.bounds`` is the full
    // node extent (all positions, not the LOD-drawn subset), so this frames the
    // whole graph even when only a few nodes draw at the fitted zoom.
    if (!shouldFitView(lastFitRef.current, fitToken, size)) return;
    lastFitRef.current = { fitToken, width: size.width, height: size.height };
    const frame = window.requestAnimationFrame(() => {
      // Capped by the largest node being framed (see fitSceneViewState).
      applyViewState(fitSceneViewState(scene.bounds, scene, size), false, false);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [fitToken, scene, size, applyViewState]);

  useEffect(() => {
    if (!focusNodeId) {
      appliedFocusNodeIdRef.current = null;
      return;
    }
    if (appliedFocusNodeIdRef.current === focusNodeId) return;
    const currentScene = sceneRef.current;
    const nodeIndex = getNodeIndexById(focusNodeId);
    if (nodeIndex == null) return;
    appliedFocusNodeIdRef.current = focusNodeId;
    const positionOffset = nodeIndex * 3;
    const frame = window.requestAnimationFrame(() => {
      applyViewState({
        target: [
          currentScene.nodePositions[positionOffset],
          currentScene.nodePositions[positionOffset + 1],
          0,
        ],
        zoom: 3,
      });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [focusNodeId, getNodeIndexById, sceneRef, applyViewState]);

  useBinaryGpuDeckLifecycle({
    containerRef,
    deckRef,
    webglAvailable,
    setWebglAvailable,
    handleViewStateChange,
    getCursor,
    size,
    hideBaseEdgeLayer,
    scene,
    sceneEdgeArrowLen,
    activeSupplementalEdgeData,
    highlightedPath,
    getNodeIndexById,
    ringOverlayNodeIds,
    selectedGroupNodeIds,
    labelData,
    controllerOptions,
    baseLayersRef,
  });

  useBinaryGpuPointerInteractions({
    containerRef,
    size,
    viewStateRef,
    deckRef,
    webglAvailableRef,
    sceneRef,
    hiddenIds,
    draggingNodeRef,
    getIncidentEdgeIndices,
    labelsForNodePositions,
    baseLayersRef,
    sceneEdgeArrowLenRef,
    setSelectionChrome,
    selectedGroupNodeIdsRef,
    getNodeIndexById,
    selectionChromeRef,
    lastLargeDragEndAtRef,
    applyViewState,
    lassoModeRef,
    setLassoState,
    backgroundDragRef,
    lassoStateRef,
    onGroupSelectionChangeRef,
    applyWorldUpdates,
    lastRecoveredClickAtRef,
    onNodeClickRef,
    onNodePositionsCommitRef,
    scheduleSceneRefresh,
    onBackgroundClickRef,
    onNodeRightClickRef,
    getGraphNodeById,
  });

  const selectionChromeScreenPoints = useMemo(() => {
    if (selectedGroupNodeIds.length === 0) return [];
    if (!activeSelectionChrome) return [];
    const viewState = viewStateSnapshot;
    const scale = Math.pow(2, viewState.zoom);
    return activeSelectionChrome.worldPoints.map(
      (point) =>
        [
          (point[0] - viewState.target[0]) * scale + size.width / 2,
          (point[1] - viewState.target[1]) * scale + size.height / 2,
        ] as [number, number],
    );
  }, [
    selectedGroupNodeIds.length,
    activeSelectionChrome,
    size,
    viewStateSnapshot,
  ]);
  const lassoPath = lassoState?.points.length
    ? pointsToSvgPath(lassoState.points, false)
    : null;
  const selectionChromePath =
    selectionChromeScreenPoints.length >= 3
      ? pointsToSvgPath(selectionChromeScreenPoints, true)
      : null;

  return (
    <div
      ref={containerRef}
      className="relative h-full w-full overflow-hidden bg-[#09090b] [&>canvas]:!absolute [&>canvas]:!left-0 [&>canvas]:!top-0"
      data-network-renderer="binary-gpu"
      data-network-binary-total-nodes={scene.nodeCount}
      data-network-binary-total-edges={
        scene.edgeStats.total + activeSupplementalEdgeData.total
      }
      data-network-binary-local-detail-active={
        localEdgeDetailEnabled ? "true" : "false"
      }
      data-network-binary-base-suppressed={hideBaseEdgeLayer ? "true" : "false"}
      data-network-binary-base-edge-limit={baseEdgeLodLimit ?? "all"}
      data-network-binary-base-rendered-edges={displayedBaseEdgeCount}
      data-network-binary-rendered-edges={
        displayedBaseEdgeCount + activeSupplementalEdgeData.rendered
      }
      data-network-binary-hidden-edges={
        scene.edgeStats.hiddenByLod +
        activeSupplementalEdgeData.hiddenByLod +
        activeSupplementalEdgeData.hiddenByViewport
      }
      data-network-binary-visible-nodes={scene.nodeStats.visible}
      data-network-binary-interaction-ready={
        scene.interactionReady ? "true" : "false"
      }
      data-network-binary-filtered-nodes={scene.nodeStats.hiddenByFilter}
      data-network-binary-filtered-edges={
        scene.edgeStats.hiddenByFilter +
        activeSupplementalEdgeData.hiddenByFilter
      }
      data-network-binary-supplemental-edges={activeSupplementalEdgeData.total}
      data-network-binary-supplemental-rendered={
        activeSupplementalEdgeData.rendered
      }
      data-network-binary-supplemental-viewport-hidden={
        activeSupplementalEdgeData.hiddenByViewport
      }
      data-network-binary-spacing-scale={scene.spacing.scale}
      data-network-binary-selected-node={selectedNodeId ?? ""}
      data-network-binary-group-count={selectedGroupNodeIds.length}
      data-network-binary-view-target={viewStateSnapshot.target
        .slice(0, 2)
        .join(",")}
      data-network-binary-view-zoom={viewStateSnapshot.zoom}
      style={{ touchAction: "none" }}
    >
      <BinaryGpuSelectionChrome
        lassoPath={lassoPath}
        selectionPath={selectionChromePath}
      />
      {webglAvailable ? null : (
        <NetworkWebglUnavailable onRetry={handleWebglRetry} />
      )}
    </div>
  );
}
