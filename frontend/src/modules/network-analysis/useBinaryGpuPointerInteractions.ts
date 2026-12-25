import { useNodeCardHover } from "./nodeCardIntent";
import { useEffect } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import type { Deck, OrthographicView } from "@deck.gl/core";
import {
  wheelZoomScale,
  zoomOrthographicViewAtScreenPoint,
} from "@/lib/wheelZoom";
import {
  safePickIndex,
  boundsOfScreenPoints,
  distanceToPolyline,
  LASSO_POINT_SPACING_PX,
  LASSO_SNAP_PX,
  MIN_LASSO_SIZE_PX,
  NODE_PICKING_RADIUS_PX,
  pointDistance,
  pointInPolygon,
  createEdgeArrowLayer,
  createEdgeLayer,
  createLabelLayer,
  createNodeLayer,
  EDGE_ARROW_LAYER_ID,
  EDGE_LAYER_ID,
  LABEL_LAYER_ID,
  NODE_LAYER_ID,
  CHROME_HIT_SLOP_PX,
  DRAG_CLICK_RECOVERY_THRESHOLD_PX,
  MAX_VIEW_ZOOM,
  MIN_VIEW_ZOOM,
  type GraphLabelDatum,
  type Size,
  type ViewState,
} from "@lodge-labs/gpu-graph";
import { unscaleGpuGraphPosition } from "./network-gpu-scene";
import type { BinaryGpuScene } from "./binaryGpuScene";
import type { Layer } from "@deck.gl/core";
import type { GraphNode } from "./types";
import type {
  DragState,
  LassoState,
  SelectionChrome,
} from "./binary-gpu-canvas-types";

interface UseBinaryGpuPointerInteractionsParams {
  containerRef: MutableRefObject<HTMLDivElement | null>;
  size: Size;
  viewStateRef: MutableRefObject<ViewState>;
  deckRef: MutableRefObject<Deck<OrthographicView> | null>;
  webglAvailableRef: MutableRefObject<boolean>;
  sceneRef: MutableRefObject<BinaryGpuScene>;
  hiddenIds?: ReadonlySet<string>;
  draggingNodeRef: MutableRefObject<DragState | null>;
  getIncidentEdgeIndices: (nodeIndices: Iterable<number>) => Set<number>;
  labelsForNodePositions: (
    nodePositions: Float32Array,
  ) => GraphLabelDatum[];
  baseLayersRef: MutableRefObject<Layer[]>;
  sceneEdgeArrowLenRef: MutableRefObject<number>;
  setSelectionChrome: Dispatch<SetStateAction<SelectionChrome | null>>;
  selectedGroupNodeIdsRef: MutableRefObject<string[]>;
  getNodeIndexById: (id: string) => number | undefined;
  selectionChromeRef: MutableRefObject<SelectionChrome | null>;
  lastLargeDragEndAtRef: MutableRefObject<number>;
  applyViewState: (
    nextViewState: ViewState,
    forceSnapshot?: boolean,
    emitViewport?: boolean,
  ) => void;
  lassoModeRef: MutableRefObject<boolean>;
  setLassoState: Dispatch<SetStateAction<LassoState | null>>;
  backgroundDragRef: MutableRefObject<{
    pointerId: number;
    startScreen: [number, number];
    lastScreen: [number, number];
  } | null>;
  lassoStateRef: MutableRefObject<LassoState | null>;
  onGroupSelectionChangeRef: MutableRefObject<
    ((nodeIds: string[]) => void) | undefined
  >;
  applyWorldUpdates: (
    updates: Array<{
      nodeId: string;
      nodeIndex: number;
      world: [number, number];
    }>,
  ) => void;
  lastRecoveredClickAtRef: MutableRefObject<number>;
  onNodeClickRef: MutableRefObject<(nodeId: string) => void>;
  onNodePositionsCommitRef: MutableRefObject<
    | ((
        before: Array<{ nodeId: string; position: [number, number] }>,
        after: Array<{ nodeId: string; position: [number, number] }>,
      ) => void)
    | undefined
  >;
  scheduleSceneRefresh: () => void;
  onBackgroundClickRef: MutableRefObject<() => void>;
  onNodeRightClickRef: MutableRefObject<
    (nodeId: string, event: MouseEvent) => void
  >;
  getGraphNodeById: (id: string) => GraphNode | undefined;
}

export function useBinaryGpuPointerInteractions(
  params: UseBinaryGpuPointerInteractionsParams,
) {
  const {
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
  } = params;

  const cardHover = useNodeCardHover();
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const currentContainer = container;

    function screenPoint(event: MouseEvent | PointerEvent): [number, number] {
      const rect = currentContainer.getBoundingClientRect();
      return [event.clientX - rect.left, event.clientY - rect.top];
    }

    function worldPoint(screen: [number, number]): [number, number] {
      const viewState = viewStateRef.current;
      const scale = Math.pow(2, viewState.zoom);
      return [
        viewState.target[0] + (screen[0] - size.width / 2) / scale,
        viewState.target[1] + (screen[1] - size.height / 2) / scale,
      ];
    }

    function screenFromWorld(world: [number, number]): [number, number] {
      const viewState = viewStateRef.current;
      const scale = Math.pow(2, viewState.zoom);
      return [
        (world[0] - viewState.target[0]) * scale + size.width / 2,
        (world[1] - viewState.target[1]) * scale + size.height / 2,
      ];
    }

    function pickNodeAt(
      screen: [number, number],
    ): { id: string; index: number } | null {
      // ``safePickIndex`` no-ops when the deck is absent or WebGL is
      // unavailable; deck.gl's ``pickObject`` throws an assertion when its
      // context never initialized, so every interaction path funnels here.
      const index = safePickIndex(deckRef.current, webglAvailableRef.current, {
        x: screen[0],
        y: screen[1],
        radius: NODE_PICKING_RADIUS_PX,
        layerIds: [NODE_LAYER_ID],
      });
      if (!sceneRef.current.interactionReady) return null;
      const id = index >= 0 ? sceneRef.current.getNodeId(index) : null;
      if (!id) return null;
      if (hiddenIds?.has(id)) return null;
      return { id, index };
    }

    function redrawLiveNodeDrag(
      updates: Array<{ nodeIndex: number; world: [number, number] }>,
    ) {
      if (updates.length === 0) return;
      const currentScene = sceneRef.current;
      const dragging = draggingNodeRef.current;
      const liveNodePositions =
        dragging?.liveNodePositions ??
        new Float32Array(currentScene.nodePositions);
      const liveEdgeSourcePositions =
        dragging?.liveEdgeSourcePositions ??
        new Float32Array(currentScene.edgeSourcePositions);
      const liveEdgeTargetPositions =
        dragging?.liveEdgeTargetPositions ??
        new Float32Array(currentScene.edgeTargetPositions);
      if (dragging) {
        dragging.liveNodePositions = liveNodePositions;
        dragging.liveEdgeSourcePositions = liveEdgeSourcePositions;
        dragging.liveEdgeTargetPositions = liveEdgeTargetPositions;
      }
      const updateByNodeIndex = new Map<number, [number, number]>();
      for (const update of updates) {
        updateByNodeIndex.set(update.nodeIndex, update.world);
        const positionOffset = update.nodeIndex * 3;
        liveNodePositions[positionOffset] = update.world[0];
        liveNodePositions[positionOffset + 1] = update.world[1];
        liveNodePositions[positionOffset + 2] = 0;
      }
      for (const edgeIndex of getIncidentEdgeIndices(
        updateByNodeIndex.keys(),
      )) {
        const edgeOffset = edgeIndex * 3;
        const sourceOffset = currentScene.edgeSourceNodeIndices[edgeIndex] * 3;
        const targetOffset = currentScene.edgeTargetNodeIndices[edgeIndex] * 3;
        liveEdgeSourcePositions[edgeOffset] = liveNodePositions[sourceOffset];
        liveEdgeSourcePositions[edgeOffset + 1] =
          liveNodePositions[sourceOffset + 1];
        liveEdgeSourcePositions[edgeOffset + 2] = 0;
        liveEdgeTargetPositions[edgeOffset] = liveNodePositions[targetOffset];
        liveEdgeTargetPositions[edgeOffset + 1] =
          liveNodePositions[targetOffset + 1];
        liveEdgeTargetPositions[edgeOffset + 2] = 0;
      }
      const liveLabels = labelsForNodePositions(liveNodePositions);
      if (dragging) {
        dragging.liveLabels = liveLabels;
      }
      deckRef.current?.setProps({
        layers: baseLayersRef.current.map((layer) =>
          layer.id === NODE_LAYER_ID
            ? createNodeLayer(currentScene, liveNodePositions)
            : layer.id === EDGE_LAYER_ID
              ? createEdgeLayer(
                  currentScene,
                  liveEdgeSourcePositions,
                  liveEdgeTargetPositions,
                )
              : layer.id === EDGE_ARROW_LAYER_ID
                ? createEdgeArrowLayer(
                    currentScene,
                    sceneEdgeArrowLenRef.current,
                    liveEdgeSourcePositions,
                    liveEdgeTargetPositions,
                  )
                : layer.id === LABEL_LAYER_ID
                  ? createLabelLayer(liveLabels)
                  : layer,
        ),
      });
    }

    function dragUpdatesFor(dragging: DragState, nextWorld: [number, number]) {
      const dx = nextWorld[0] - dragging.originalWorld[0];
      const dy = nextWorld[1] - dragging.originalWorld[1];
      return dragging.group.map((member) => ({
        nodeId: member.nodeId,
        nodeIndex: member.nodeIndex,
        world: [member.originalWorld[0] + dx, member.originalWorld[1] + dy] as [
          number,
          number,
        ],
      }));
    }

    function moveSelectionChrome(
      dragging: DragState,
      nextWorld: [number, number],
    ) {
      const originalChrome = dragging.originalChromeWorldPoints;
      if (!originalChrome) return;
      const dx = nextWorld[0] - dragging.originalWorld[0];
      const dy = nextWorld[1] - dragging.originalWorld[1];
      setSelectionChrome(
        (current) =>
          current && {
            ...current,
            worldPoints: originalChrome.map((point) => [
              point[0] + dx,
              point[1] + dy,
            ]),
          },
      );
    }

    function selectedDragGroupFor(picked: { id: string; index: number }) {
      const currentScene = sceneRef.current;
      const selectedIds = selectedGroupNodeIdsRef.current;
      const groupIds =
        selectedIds.length > 1 && selectedIds.includes(picked.id)
          ? selectedIds
          : [picked.id];
      return groupIds.flatMap((nodeId) => {
        const nodeIndex = getNodeIndexById(nodeId);
        if (nodeIndex == null) return [];
        const positionOffset = nodeIndex * 3;
        return [
          {
            nodeId,
            nodeIndex,
            originalWorld: [
              currentScene.nodePositions[positionOffset],
              currentScene.nodePositions[positionOffset + 1],
            ] as [number, number],
          },
        ];
      });
    }

    function selectedChromeDragGroup() {
      const currentScene = sceneRef.current;
      return selectedGroupNodeIdsRef.current.flatMap((nodeId) => {
        const nodeIndex = getNodeIndexById(nodeId);
        if (nodeIndex == null) return [];
        const positionOffset = nodeIndex * 3;
        return [
          {
            nodeId,
            nodeIndex,
            originalWorld: [
              currentScene.nodePositions[positionOffset],
              currentScene.nodePositions[positionOffset + 1],
            ] as [number, number],
          },
        ];
      });
    }

    function lassoNodeIds(points: Array<[number, number]>) {
      const bounds = boundsOfScreenPoints(points);
      const currentScene = sceneRef.current;
      const ids: string[] = [];
      for (let index = 0; index < currentScene.nodeCount; index += 1) {
        const id = currentScene.getNodeId(index);
        if (hiddenIds?.has(id)) continue;
        const positionOffset = index * 3;
        const screen = screenFromWorld([
          currentScene.nodePositions[positionOffset],
          currentScene.nodePositions[positionOffset + 1],
        ]);
        const inLooseBounds =
          screen[0] >= bounds.minX - LASSO_SNAP_PX &&
          screen[0] <= bounds.maxX + LASSO_SNAP_PX &&
          screen[1] >= bounds.minY - LASSO_SNAP_PX &&
          screen[1] <= bounds.maxY + LASSO_SNAP_PX;
        if (!inLooseBounds) continue;
        if (
          pointInPolygon(screen, points) ||
          distanceToPolyline(screen, points) <= LASSO_SNAP_PX
        ) {
          ids.push(id);
        }
      }
      return ids;
    }

    function chromeScreenPoints() {
      const chrome = selectionChromeRef.current;
      if (!chrome) return [];
      return chrome.worldPoints.map(screenFromWorld);
    }

    function hitSelectionChrome(screen: [number, number]) {
      if (selectedGroupNodeIdsRef.current.length === 0) return false;
      const points = chromeScreenPoints();
      if (points.length < 3) return false;
      return (
        pointInPolygon(screen, points) ||
        distanceToPolyline(screen, [...points, points[0]]) <= CHROME_HIT_SLOP_PX
      );
    }

    function handleWheel(event: WheelEvent) {
      event.preventDefault();
      event.stopPropagation();
      lastLargeDragEndAtRef.current = performance.now();
      const screen = screenPoint(event);
      applyViewState(
        zoomOrthographicViewAtScreenPoint({
          viewState: viewStateRef.current,
          screenPoint: { x: screen[0], y: screen[1] },
          viewport: size,
          scale: wheelZoomScale(event),
          minZoom: MIN_VIEW_ZOOM,
          maxZoom: MAX_VIEW_ZOOM,
        }),
      );
    }

    function handlePointerDown(event: PointerEvent) {
      if (event.button !== 0) return;
      const screen = screenPoint(event);
      const picked = pickNodeAt(screen);
      if (!picked && hitSelectionChrome(screen)) {
        event.preventDefault();
        event.stopPropagation();
        backgroundDragRef.current = null;
        const pointerWorld = worldPoint(screen);
        const dragGroup = selectedChromeDragGroup();
        if (dragGroup.length === 0) return;
        draggingNodeRef.current = {
          nodeId: dragGroup[0].nodeId,
          nodeIndex: dragGroup[0].nodeIndex,
          startScreen: screen,
          lastScreen: screen,
          originalWorld: pointerWorld,
          pointerOffset: [0, 0],
          world: pointerWorld,
          group: dragGroup,
          originalChromeWorldPoints: selectionChromeRef.current?.worldPoints,
        };
        try {
          currentContainer.setPointerCapture(event.pointerId);
        } catch {
          // Synthetic tests can dispatch pointer events without browser capture.
        }
        return;
      }
      if (!picked && (lassoModeRef.current || event.shiftKey)) {
        event.preventDefault();
        event.stopPropagation();
        setLassoState({
          pointerId: event.pointerId,
          points: [screen],
        });
        try {
          currentContainer.setPointerCapture(event.pointerId);
        } catch {
          // Synthetic tests can dispatch pointer events without browser capture.
        }
        return;
      }
      if (!picked) {
        backgroundDragRef.current = {
          pointerId: event.pointerId,
          startScreen: screen,
          lastScreen: screen,
        };
        return;
      }
      backgroundDragRef.current = null;
      event.preventDefault();
      event.stopPropagation();
      try {
        currentContainer.setPointerCapture(event.pointerId);
      } catch {
        // Synthetic tests can dispatch pointer events without browser capture.
      }
      const currentScene = sceneRef.current;
      const positionOffset = picked.index * 3;
      const nodeWorld: [number, number] = [
        currentScene.nodePositions[positionOffset],
        currentScene.nodePositions[positionOffset + 1],
      ];
      const pointerWorld = worldPoint(screen);
      const dragGroup = selectedDragGroupFor(picked);
      draggingNodeRef.current = {
        nodeId: picked.id,
        nodeIndex: picked.index,
        startScreen: screen,
        lastScreen: screen,
        originalWorld: nodeWorld,
        pointerOffset: [
          nodeWorld[0] - pointerWorld[0],
          nodeWorld[1] - pointerWorld[1],
        ],
        world: nodeWorld,
        group: dragGroup,
        originalChromeWorldPoints:
          dragGroup.length > 1 &&
          selectedGroupNodeIdsRef.current.includes(picked.id)
            ? selectionChromeRef.current?.worldPoints
            : undefined,
      };
    }

    function handlePointerMove(event: PointerEvent) {
      if (event.buttons === 0) cardHover(() => pickNodeAt(screenPoint(event))?.id ?? null);
      const currentLasso = lassoStateRef.current;
      if (currentLasso?.pointerId === event.pointerId) {
        event.preventDefault();
        event.stopPropagation();
        const screen = screenPoint(event);
        const lastPoint = currentLasso.points[currentLasso.points.length - 1];
        if (
          lastPoint &&
          pointDistance(lastPoint, screen) < LASSO_POINT_SPACING_PX
        ) {
          return;
        }
        setLassoState({
          pointerId: currentLasso.pointerId,
          points: [...currentLasso.points, screen],
        });
        return;
      }
      const backgroundDrag = backgroundDragRef.current;
      if (backgroundDrag?.pointerId === event.pointerId) {
        backgroundDrag.lastScreen = screenPoint(event);
      }
      const dragging = draggingNodeRef.current;
      if (!dragging) return;
      event.preventDefault();
      event.stopPropagation();
      const screen = screenPoint(event);
      const pointerWorld = worldPoint(screen);
      const nextWorld: [number, number] = [
        pointerWorld[0] + dragging.pointerOffset[0],
        pointerWorld[1] + dragging.pointerOffset[1],
      ];
      dragging.lastScreen = screen;
      dragging.world = nextWorld;
      const updates = dragUpdatesFor(dragging, nextWorld);
      redrawLiveNodeDrag(updates);
      if (selectedGroupNodeIdsRef.current.length > 1) {
        moveSelectionChrome(dragging, nextWorld);
      }
    }

    function handlePointerUp(event: PointerEvent) {
      const currentLasso = lassoStateRef.current;
      if (currentLasso?.pointerId === event.pointerId) {
        event.preventDefault();
        event.stopPropagation();
        const finalScreen = screenPoint(event);
        const lastPoint = currentLasso.points[currentLasso.points.length - 1];
        const points =
          lastPoint &&
          pointDistance(lastPoint, finalScreen) < LASSO_POINT_SPACING_PX
            ? currentLasso.points
            : [...currentLasso.points, finalScreen];
        const bounds = boundsOfScreenPoints(points);
        const lassoDistance = Math.max(
          bounds.maxX - bounds.minX,
          bounds.maxY - bounds.minY,
        );
        setLassoState(null);
        try {
          if (currentContainer.hasPointerCapture(event.pointerId)) {
            currentContainer.releasePointerCapture(event.pointerId);
          }
        } catch {
          // See the matching setPointerCapture guard above.
        }
        if (lassoDistance >= MIN_LASSO_SIZE_PX) {
          const selectedIds = lassoNodeIds(points);
          onGroupSelectionChangeRef.current?.(selectedIds);
          setSelectionChrome(
            selectedIds.length > 0
              ? {
                  selectedIds: new Set(selectedIds),
                  worldPoints: points.map((point) => worldPoint(point)),
                }
              : null,
          );
          lastLargeDragEndAtRef.current = performance.now();
        }
        return;
      }
      const backgroundDrag = backgroundDragRef.current;
      if (backgroundDrag?.pointerId === event.pointerId) {
        backgroundDrag.lastScreen = screenPoint(event);
        const backgroundDistance = Math.hypot(
          backgroundDrag.lastScreen[0] - backgroundDrag.startScreen[0],
          backgroundDrag.lastScreen[1] - backgroundDrag.startScreen[1],
        );
        if (backgroundDistance >= DRAG_CLICK_RECOVERY_THRESHOLD_PX) {
          lastLargeDragEndAtRef.current = performance.now();
        }
        backgroundDragRef.current = null;
      }
      const dragging = draggingNodeRef.current;
      if (!dragging) return;
      event.preventDefault();
      event.stopPropagation();
      const screen = screenPoint(event);
      const pointerWorld = worldPoint(screen);
      dragging.lastScreen = screen;
      dragging.world = [
        pointerWorld[0] + dragging.pointerOffset[0],
        pointerWorld[1] + dragging.pointerOffset[1],
      ];
      draggingNodeRef.current = null;
      try {
        if (currentContainer.hasPointerCapture(event.pointerId)) {
          currentContainer.releasePointerCapture(event.pointerId);
        }
      } catch {
        // See the matching setPointerCapture guard above.
      }
      const screenDistance = Math.hypot(
        dragging.lastScreen[0] - dragging.startScreen[0],
        dragging.lastScreen[1] - dragging.startScreen[1],
      );
      if (screenDistance < DRAG_CLICK_RECOVERY_THRESHOLD_PX) {
        const resetUpdates = dragging.group.map((member) => ({
          nodeId: member.nodeId,
          nodeIndex: member.nodeIndex,
          world: member.originalWorld,
        }));
        applyWorldUpdates(resetUpdates);
        lastRecoveredClickAtRef.current = performance.now();
        onNodeClickRef.current?.(dragging.nodeId);
      } else {
        const updates = dragUpdatesFor(dragging, dragging.world);
        const currentScene = sceneRef.current;
        const before = dragging.group.map((member) => ({
          nodeId: member.nodeId,
          position: unscaleGpuGraphPosition(
            member.originalWorld,
            currentScene.spacing,
          ),
        }));
        const after = updates.map((update) => ({
          nodeId: update.nodeId,
          position: unscaleGpuGraphPosition(update.world, currentScene.spacing),
        }));
        onNodePositionsCommitRef.current?.(before, after);
        applyWorldUpdates(updates);
        lastLargeDragEndAtRef.current = performance.now();
      }
      scheduleSceneRefresh();
    }

    function handleClick(event: MouseEvent) {
      if (event.button !== 0) return;
      if (event.defaultPrevented) return;
      if (performance.now() - lastLargeDragEndAtRef.current < 80) return;
      if (performance.now() - lastRecoveredClickAtRef.current < 80) return;
      const screen = screenPoint(event);
      if (hitSelectionChrome(screen)) {
        event.preventDefault();
        return;
      }
      const picked = pickNodeAt(screen);
      if (picked) {
        event.preventDefault();
        onNodeClickRef.current?.(picked.id);
        return;
      }
      onBackgroundClickRef.current?.();
    }

    function handleContextMenu(event: MouseEvent) {
      const picked = pickNodeAt(screenPoint(event));
      if (!picked) return;
      event.preventDefault();
      onNodeRightClickRef.current?.(picked.id, event);
    }

    currentContainer.addEventListener("pointerdown", handlePointerDown, true);
    const clearCardHover = () => cardHover(null);
    currentContainer.addEventListener("pointerleave", clearCardHover);
    currentContainer.addEventListener("pointermove", handlePointerMove, true);
    currentContainer.addEventListener("pointerup", handlePointerUp, true);
    currentContainer.addEventListener("pointercancel", handlePointerUp, true);
    currentContainer.addEventListener("wheel", handleWheel, {
      passive: false,
      capture: true,
    });
    currentContainer.addEventListener("click", handleClick);
    currentContainer.addEventListener("contextmenu", handleContextMenu);
    return () => {
      currentContainer.removeEventListener("pointerleave", clearCardHover);
      currentContainer.removeEventListener(
        "pointerdown",
        handlePointerDown,
        true,
      );
      currentContainer.removeEventListener(
        "pointermove",
        handlePointerMove,
        true,
      );
      currentContainer.removeEventListener("pointerup", handlePointerUp, true);
      currentContainer.removeEventListener(
        "pointercancel",
        handlePointerUp,
        true,
      );
      currentContainer.removeEventListener("wheel", handleWheel, true);
      currentContainer.removeEventListener("click", handleClick);
      currentContainer.removeEventListener("contextmenu", handleContextMenu);
    };
  }, [
    cardHover,
    size,
    hiddenIds,
    getGraphNodeById,
    getNodeIndexById,
    getIncidentEdgeIndices,
    labelsForNodePositions,
    applyWorldUpdates,
    sceneRef,
    sceneEdgeArrowLenRef,
    applyViewState,
    scheduleSceneRefresh,
    onNodeClickRef,
    onNodeRightClickRef,
    onBackgroundClickRef,
    onGroupSelectionChangeRef,
    onNodePositionsCommitRef,
    selectedGroupNodeIdsRef,
    lassoStateRef,
    selectionChromeRef,
    lassoModeRef,
    webglAvailableRef,
    containerRef,
    viewStateRef,
    deckRef,
    draggingNodeRef,
    baseLayersRef,
    setSelectionChrome,
    lastLargeDragEndAtRef,
    setLassoState,
    backgroundDragRef,
    lastRecoveredClickAtRef,
  ]);
}
