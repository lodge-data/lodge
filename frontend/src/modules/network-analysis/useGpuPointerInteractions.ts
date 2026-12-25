import { useNodeCardHover } from "./nodeCardIntent";
import type { Deck, OrthographicView } from "@deck.gl/core";
import { useEffect } from "react";
import type { MutableRefObject } from "react";
import {
  wheelZoomScale,
  zoomOrthographicViewAtScreenPoint,
} from "@/lib/wheelZoom";
import {
  pinGraphNodePosition,
  unscaleGpuGraphPosition,
  type GpuNetworkScene,
} from "./network-gpu-scene";
import {
  DRAG_CLICK_RECOVERY_THRESHOLD_PX,
  isGpuNodeDatum,
  MAX_VIEW_ZOOM,
  MIN_VIEW_ZOOM,
  NODE_LAYER_ID,
  NODE_PICKING_RADIUS_PX,
  type DragState,
  type Size,
  type ViewState,
} from "./gpuNetworkView";
import type { GraphNode } from "./types";

interface UseGpuPointerInteractionsParams {
  containerRef: MutableRefObject<HTMLDivElement | null>;
  size: Size;
  graphNodeById: Map<string, GraphNode>;
  sceneRef: MutableRefObject<GpuNetworkScene>;
  applyViewState: (nextViewState: ViewState, emitViewport?: boolean) => void;
  scheduleSceneRefresh: () => void;
  onNodeClickRef: MutableRefObject<((nodeId: string) => void) | undefined>;
  onNodeRightClickRef: MutableRefObject<
    ((nodeId: string, event: MouseEvent) => void) | undefined
  >;
  onBackgroundClickRef: MutableRefObject<(() => void) | undefined>;
  viewStateRef: MutableRefObject<ViewState>;
  draggingNodeRef: MutableRefObject<DragState | null>;
  backgroundDragRef: MutableRefObject<{
    pointerId: number;
    startScreen: [number, number];
    lastScreen: [number, number];
  } | null>;
  lastLargeDragEndAtRef: MutableRefObject<number>;
  lastRecoveredClickAtRef: MutableRefObject<number>;
  deckRef: MutableRefObject<Deck<OrthographicView> | null>;
}

export function useGpuPointerInteractions(
  params: UseGpuPointerInteractionsParams,
) {
  const {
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

    function pickNodeAt(screen: [number, number]) {
      const picked = deckRef.current?.pickObject({
        x: screen[0],
        y: screen[1],
        radius: NODE_PICKING_RADIUS_PX,
        layerIds: [NODE_LAYER_ID],
      });
      return isGpuNodeDatum(picked?.object) ? picked.object : null;
    }

    function pinDraggedNode(event: PointerEvent) {
      const dragging = draggingNodeRef.current;
      if (!dragging) return;
      const screen = screenPoint(event);
      dragging.lastScreen = screen;
      const pointerWorld = worldPoint(screen);
      const nextWorld: [number, number] = [
        pointerWorld[0] + dragging.pointerOffset[0],
        pointerWorld[1] + dragging.pointerOffset[1],
      ];
      dragging.world = nextWorld;
      const node = graphNodeById.get(dragging.nodeId);
      if (!node) return;
      pinGraphNodePosition(
        node,
        unscaleGpuGraphPosition(nextWorld, sceneRef.current.spacing),
      );
      scheduleSceneRefresh();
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
      const pointerWorld = worldPoint(screen);
      draggingNodeRef.current = {
        nodeId: picked.id,
        startScreen: screen,
        lastScreen: screen,
        originalWorld: picked.position,
        pointerOffset: [
          picked.position[0] - pointerWorld[0],
          picked.position[1] - pointerWorld[1],
        ],
        world: picked.position,
      };
    }

    function handlePointerMove(event: PointerEvent) {
      if (event.buttons === 0) cardHover(() => pickNodeAt(screenPoint(event))?.id ?? null);
      const backgroundDrag = backgroundDragRef.current;
      if (backgroundDrag?.pointerId === event.pointerId) {
        backgroundDrag.lastScreen = screenPoint(event);
      }
      if (!draggingNodeRef.current) return;
      event.preventDefault();
      event.stopPropagation();
      pinDraggedNode(event);
    }

    function handlePointerUp(event: PointerEvent) {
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
      pinDraggedNode(event);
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
        const node = graphNodeById.get(dragging.nodeId);
        if (node) {
          pinGraphNodePosition(
            node,
            unscaleGpuGraphPosition(
              dragging.originalWorld,
              sceneRef.current.spacing,
            ),
          );
          scheduleSceneRefresh();
        }
        lastRecoveredClickAtRef.current = performance.now();
        onNodeClickRef.current?.(dragging.nodeId);
      } else {
        lastLargeDragEndAtRef.current = performance.now();
      }
    }

    function handleClick(event: MouseEvent) {
      if (event.button !== 0) return;
      if (event.defaultPrevented) return;
      if (performance.now() - lastLargeDragEndAtRef.current < 80) return;
      if (performance.now() - lastRecoveredClickAtRef.current < 80) return;
      const picked = pickNodeAt(screenPoint(event));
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
    graphNodeById,
    sceneRef,
    applyViewState,
    scheduleSceneRefresh,
    onNodeClickRef,
    onNodeRightClickRef,
    onBackgroundClickRef,
    backgroundDragRef,
    containerRef,
    deckRef,
    draggingNodeRef,
    lastLargeDragEndAtRef,
    lastRecoveredClickAtRef,
    viewStateRef,
  ]);
}
