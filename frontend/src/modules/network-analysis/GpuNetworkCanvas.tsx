import {
  COORDINATE_SYSTEM,
  Deck,
  OrthographicView,
  type Layer,
  type OrthographicViewState,
  type ViewStateChangeParameters,
} from "@deck.gl/core";
import { LineLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLatest } from "@/hooks/useLatest";
import {
  buildGpuNetworkScene,
  DEFAULT_GPU_GRAPH_SPACING_SCALE,
  nodeGpuPosition,
  pinGraphNodePosition,
  type GpuEdgeDatum,
  type GpuLabelDatum,
  type GpuNodeDatum,
} from "./network-gpu-scene";
import {
  ARROW_BASE_EDGE_LIMIT,
  createObjectEdgeArrowLayer,
  VIEWPORT_EDGE_DETAIL_ZOOM_THRESHOLD,
  VIEWPORT_REFETCH_DEBOUNCE_MS,
  viewportBoundsFromState,
  type ViewportChange,
} from "@lodge-labs/gpu-graph";
import {
  cappedDevicePixelRatio,
  DEFAULT_VIEW_STATE,
  EDGE_ARROW_LAYER_ID,
  EDGE_LAYER_ID,
  fitViewState,
  INITIAL_RENDER_ZOOM,
  LABEL_LAYER_ID,
  NODE_LAYER_ID,
  NODE_PICKING_RADIUS_PX,
  normalizeViewState,
  renderViewStateForZoom,
  renderViewStatesEqual,
  type DragState,
  type RenderViewState,
  type Size,
  type ViewState,
} from "./gpuNetworkView";
import { useGpuPointerInteractions } from "./useGpuPointerInteractions";
import type { GraphEdge, GraphNode, NetworkCanvasGroupAction } from "./types";

interface GpuNetworkCanvasProps {
  nodes: GraphNode[];
  edges: GraphEdge[];
  highlightedPath: string[];
  highlightedNodeIds?: string[];
  groupAction?: NetworkCanvasGroupAction | null;
  selectedNodeId: string | null;
  onNodeClick: (nodeId: string) => void;
  onNodeRightClick: (nodeId: string, event: MouseEvent) => void;
  onBackgroundClick: () => void;
  focusNodeId?: string | null;
  hiddenIds?: ReadonlySet<string>;
  spotlightKeys?: ReadonlySet<string>;
  asOfEpochSeconds?: number | null;
  spacingScale?: number;
  /** Fires (debounced) when the visible bounds change, for viewport-streamed
   *  windowing. Bounds are in projection coordinates (identity spacing). */
  onViewportChange?: (change: ViewportChange) => void;
  /** Auto-fit the camera only when this changes (a real reload), NOT on every
   *  ``nodes`` change, so viewport streaming never recenters the view. */
  fitToken?: number;
}

export function GpuNetworkCanvas({
  nodes,
  edges,
  highlightedPath,
  highlightedNodeIds,
  groupAction = null,
  selectedNodeId,
  onNodeClick,
  onNodeRightClick,
  onBackgroundClick,
  focusNodeId,
  hiddenIds,
  spotlightKeys,
  asOfEpochSeconds = null,
  spacingScale = DEFAULT_GPU_GRAPH_SPACING_SCALE,
  onViewportChange,
  fitToken = 0,
}: GpuNetworkCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const deckRef = useRef<Deck<OrthographicView> | null>(null);
  const viewStateRef = useRef<ViewState>(DEFAULT_VIEW_STATE);
  const [size, setSize] = useState<Size>({ width: 1, height: 1 });
  const [renderViewState, setRenderViewState] = useState<RenderViewState>(() =>
    renderViewStateForZoom(INITIAL_RENDER_ZOOM),
  );
  const lastFitRef = useRef<{
    fitToken: number;
    width: number;
    height: number;
  } | null>(null);
  const draggingNodeRef = useRef<DragState | null>(null);
  const backgroundDragRef = useRef<{
    pointerId: number;
    startScreen: [number, number];
    lastScreen: [number, number];
  } | null>(null);
  const lastLargeDragEndAtRef = useRef(0);
  const lastRecoveredClickAtRef = useRef(0);
  const refreshFrameRef = useRef<number | null>(null);
  const baselinePositionsRef = useRef<{
    nodes: GraphNode[];
    positions: Map<string, [number, number]>;
  } | null>(null);

  const onNodeClickRef = useLatest(onNodeClick);
  const onNodeRightClickRef = useLatest(onNodeRightClick);
  const onBackgroundClickRef = useLatest(onBackgroundClick);
  const edgeLodLimit = renderViewState.edgeLodLimit;

  const graphNodeById = useMemo(() => {
    const lookup = new Map<string, GraphNode>();
    for (const node of nodes) lookup.set(String(node.id), node);
    return lookup;
  }, [nodes]);

  const includeAllLabels = renderViewState.includeAllLabels;
  const scene = useMemo(
    () =>
      buildGpuNetworkScene({
        nodes,
        edges,
        highlightedPath,
        highlightedNodeIds,
        selectedNodeId,
        hiddenIds,
        spotlightKeys,
        asOfEpochSeconds,
        includeAllLabels,
        edgeLodLimit,
        spacingScale,
      }),
    [
      nodes,
      edges,
      highlightedPath,
      highlightedNodeIds,
      selectedNodeId,
      hiddenIds,
      spotlightKeys,
      asOfEpochSeconds,
      includeAllLabels,
      edgeLodLimit,
      spacingScale,
    ],
  );
  const sceneRef = useLatest(scene);

  const scheduleSceneRefresh = useCallback(() => {
    if (refreshFrameRef.current !== null) return;
    refreshFrameRef.current = window.requestAnimationFrame(() => {
      refreshFrameRef.current = null;
      deckRef.current?.redraw();
    });
  }, []);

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

  useEffect(() => {
    if (!groupAction) return;
    if (
      groupAction.nodeIds.length === 0 &&
      groupAction.type !== "reset_positions"
    )
      return;
    const restorePositionById =
      groupAction.type === "restore_positions"
        ? new Map(
            groupAction.positions?.map((item) => [item.nodeId, item.position]),
          )
        : null;
    const baseline = baselinePositionsRef.current;
    let changed = false;
    const targetIds = new Set(
      groupAction.type === "reset_positions"
        ? nodes.map((node) => String(node.id))
        : groupAction.nodeIds,
    );
    for (const node of nodes) {
      const nodeId = String(node.id);
      if (!targetIds.has(nodeId)) continue;
      const position =
        groupAction.type === "restore_positions"
          ? restorePositionById?.get(nodeId)
          : groupAction.type === "reset_positions"
            ? baseline?.positions.get(nodeId)
            : nodeGpuPosition(node);
      if (!position) continue;
      pinGraphNodePosition(node, position);
      changed = true;
    }
    if (changed) scheduleSceneRefresh();
  }, [groupAction, nodes, scheduleSceneRefresh]);

  useEffect(
    () => () => {
      if (refreshFrameRef.current !== null) {
        window.cancelAnimationFrame(refreshFrameRef.current);
      }
    },
    [],
  );

  // Debounced viewport-bounds emit for viewport-streamed windowing (mirrors
  // BinaryGpuNetworkCanvas). Refs keep handleViewStateChange identity stable.
  const onViewportChangeRef = useLatest(onViewportChange);
  const sizeRef = useLatest(size);
  const viewportDebounceRef = useRef<number | null>(null);
  const emitViewportBounds = useCallback(() => {
    if (!onViewportChangeRef.current) return;
    if (viewportDebounceRef.current != null) {
      window.clearTimeout(viewportDebounceRef.current);
    }
    viewportDebounceRef.current = window.setTimeout(() => {
      viewportDebounceRef.current = null;
      const emit = onViewportChangeRef.current;
      const currentSize = sizeRef.current;
      if (!emit || currentSize.width <= 1 || currentSize.height <= 1) return;
      const currentViewState = viewStateRef.current;
      emit({
        bounds: viewportBoundsFromState(currentViewState, currentSize),
        zoom: currentViewState.zoom,
        localDetail:
          currentViewState.zoom >= VIEWPORT_EDGE_DETAIL_ZOOM_THRESHOLD,
      });
    }, VIEWPORT_REFETCH_DEBOUNCE_MS);
  }, [onViewportChangeRef, sizeRef]);
  useEffect(() => {
    return () => {
      if (viewportDebounceRef.current != null) {
        window.clearTimeout(viewportDebounceRef.current);
      }
    };
  }, []);

  const applyViewState = useCallback(
    (nextViewState: ViewState, emitViewport = true) => {
      viewStateRef.current = nextViewState;
      const nextRenderViewState = renderViewStateForZoom(nextViewState.zoom);
      setRenderViewState((previous) =>
        renderViewStatesEqual(previous, nextRenderViewState)
          ? previous
          : nextRenderViewState,
      );
      deckRef.current?.setProps({ initialViewState: nextViewState });
      if (emitViewport) emitViewportBounds();
    },
    [emitViewportBounds],
  );

  const handleViewStateChange = useCallback(
    ({
      viewState: nextViewState,
    }: ViewStateChangeParameters<OrthographicViewState>) => {
      const normalized = normalizeViewState(nextViewState);
      viewStateRef.current = normalized;
      const nextRenderViewState = renderViewStateForZoom(normalized.zoom);
      setRenderViewState((previous) =>
        renderViewStatesEqual(previous, nextRenderViewState)
          ? previous
          : nextRenderViewState,
      );
      emitViewportBounds();
    },
    [emitViewportBounds],
  );

  const getCursor = useCallback(
    ({
      isDragging,
      isHovering,
    }: {
      isDragging: boolean;
      isHovering: boolean;
    }) =>
      draggingNodeRef.current || isDragging
        ? "grabbing"
        : isHovering
          ? "pointer"
          : "grab",
    [],
  );

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setSize({
        width: Math.max(1, width),
        height: Math.max(1, height),
      });
    });
    observer.observe(container);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const container = containerRef.current;
    if (!container || deckRef.current) return;
    deckRef.current = new Deck<OrthographicView>({
      parent: container,
      views: new OrthographicView({ id: "network" }),
      controller: {
        dragPan: true,
        scrollZoom: false,
        doubleClickZoom: true,
      },
      useDevicePixels: cappedDevicePixelRatio(),
      pickingRadius: NODE_PICKING_RADIUS_PX,
      initialViewState: DEFAULT_VIEW_STATE,
      onViewStateChange: handleViewStateChange,
      getCursor,
    });
    return () => {
      deckRef.current?.finalize();
      deckRef.current = null;
    };
  }, [handleViewStateChange, getCursor]);

  useEffect(() => {
    const lastFit = lastFitRef.current;
    // Fit on a real reload (fitToken change), NOT on every node-set swap --
    // viewport streaming changes ``nodes`` constantly and must not recenter.
    const dataChanged = !lastFit || lastFit.fitToken !== fitToken;
    const sizeBecameAvailable =
      lastFit !== null &&
      (lastFit.width <= 1 || lastFit.height <= 1) &&
      size.width > 1 &&
      size.height > 1;
    if (!dataChanged && !sizeBecameAvailable) return;
    lastFitRef.current = { fitToken, width: size.width, height: size.height };
    const frame = window.requestAnimationFrame(() => {
      applyViewState(fitViewState(scene.bounds, size), false);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [fitToken, scene.bounds, size, applyViewState]);

  useEffect(() => {
    if (!focusNodeId) return;
    const node = scene.nodeById.get(focusNodeId);
    if (!node) return;
    const frame = window.requestAnimationFrame(() => {
      applyViewState({
        target: [node.position[0], node.position[1], 0],
        zoom: 3,
      });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [focusNodeId, scene.nodeById, applyViewState]);

  useEffect(() => {
    function handleEscape(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      if (event.defaultPrevented) return;
      const active = document.activeElement;
      if (active instanceof HTMLElement && active.closest('[role="dialog"]')) {
        return;
      }
      onBackgroundClickRef.current?.();
    }
    window.addEventListener("keydown", handleEscape);
    return () => window.removeEventListener("keydown", handleEscape);
  }, [onBackgroundClickRef]);

  useGpuPointerInteractions({
    containerRef,
    size,
    graphNodeById,
    sceneRef,
    applyViewState,
    scheduleSceneRefresh,
    onNodeClickRef,
    onNodeRightClickRef,
    onBackgroundClickRef,
    viewStateRef,
    draggingNodeRef,
    backgroundDragRef,
    lastLargeDragEndAtRef,
    lastRecoveredClickAtRef,
    deckRef,
  });

  useEffect(() => {
    const layers: Layer[] = [
      new LineLayer<GpuEdgeDatum>({
        id: EDGE_LAYER_ID,
        data: scene.edges,
        coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
        getSourcePosition: (edge) => [
          edge.sourcePosition[0],
          edge.sourcePosition[1],
          0,
        ],
        getTargetPosition: (edge) => [
          edge.targetPosition[0],
          edge.targetPosition[1],
          0,
        ],
        getColor: (edge) => edge.color,
        getWidth: (edge) => edge.width,
        widthUnits: "pixels",
        pickable: false,
      }),
      // Skip arrowheads on very dense graphs so the overview isn't carpeted
      // with triangles (mirrors the binary path's base-edge arrow gate).
      ...(scene.edges.length <= ARROW_BASE_EDGE_LIMIT
        ? [
            createObjectEdgeArrowLayer<GpuEdgeDatum>({
              id: EDGE_ARROW_LAYER_ID,
              data: scene.edges,
              getSourcePosition: (edge) => edge.sourcePosition,
              getTargetPosition: (edge) => edge.targetPosition,
              getColor: (edge) => edge.color,
            }),
          ]
        : []),
      new ScatterplotLayer<GpuNodeDatum>({
        id: NODE_LAYER_ID,
        data: scene.nodes,
        coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
        getPosition: (node) => [node.position[0], node.position[1], 0],
        getRadius: (node) => node.radius,
        getFillColor: (node) => node.fillColor,
        getLineColor: (node) => node.lineColor,
        getLineWidth: (node) => node.lineWidth,
        radiusUnits: "common",
        lineWidthUnits: "pixels",
        filled: true,
        stroked: true,
        pickable: true,
      }),
    ];
    if (scene.labels.length > 0) {
      layers.push(
        new TextLayer<GpuLabelDatum>({
          id: LABEL_LAYER_ID,
          data: scene.labels,
          coordinateSystem: COORDINATE_SYSTEM.CARTESIAN,
          getPosition: (label) => [label.position[0], label.position[1], 0],
          getText: (label) => label.label,
          getColor: (label) => label.color,
          getPixelOffset: (label) => label.offset,
          getSize: 10,
          sizeUnits: "pixels",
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
        }),
      );
    }

    deckRef.current?.setProps({
      width: size.width,
      height: size.height,
      layers,
      onViewStateChange: handleViewStateChange,
      getCursor,
    });
  }, [size, scene, handleViewStateChange, getCursor]);

  return (
    <div
      ref={containerRef}
      className="relative h-full w-full overflow-hidden bg-[#09090b] [&>canvas]:!absolute [&>canvas]:!left-0 [&>canvas]:!top-0"
      data-network-renderer="gpu"
      data-network-gpu-total-edges={scene.edgeStats.total}
      data-network-gpu-rendered-edges={scene.edgeStats.rendered}
      data-network-gpu-hidden-edges={scene.edgeStats.hiddenByLod}
      data-network-gpu-spacing-scale={scene.spacing.scale}
      style={{ touchAction: "none" }}
    />
  );
}
