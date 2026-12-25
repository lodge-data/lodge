import { useCallback, useEffect, useMemo, useRef } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import type {
  Deck,
  OrthographicView,
  OrthographicViewState,
  ViewStateChangeParameters,
} from "@deck.gl/core";
import { useLatest } from "@/hooks/useLatest";
import {
  normalizeViewState,
  renderViewStateForViewport,
  renderViewStatesEqual,
  VIEWPORT_LABEL_REFRESH_DEBOUNCE_MS,
  viewportBoundsEqual,
  quantizeLabelZoom,
  type RenderViewState,
  type Size,
  type ViewState,
  VIEWPORT_REFETCH_DEBOUNCE_MS,
  viewportBoundsFromState,
  type ViewportBounds,
  type ViewportChange,
} from "@lodge-labs/gpu-graph";
import type { BinaryGpuScene } from "./binaryGpuScene";

interface UseBinaryGpuViewSyncParams {
  size: Size;
  sceneRef: MutableRefObject<BinaryGpuScene>;
  selectionChromeRef: MutableRefObject<{
    selectedIds: ReadonlySet<string>;
  } | null>;
  lassoActive: boolean;
  draggingNodeRef: MutableRefObject<unknown>;
  lassoStateRef: MutableRefObject<{ pointerId: number } | null>;
  lassoModeRef: MutableRefObject<boolean>;
  deckRef: MutableRefObject<Deck<OrthographicView> | null>;
  viewStateRef: MutableRefObject<ViewState>;
  onViewportChange?: (change: ViewportChange) => void;
  setRenderViewState: Dispatch<SetStateAction<RenderViewState>>;
  setSupplementalViewportBounds: Dispatch<
    SetStateAction<ViewportBounds | null>
  >;
  setViewStateSnapshot: Dispatch<SetStateAction<ViewState>>;
  /** The live camera zoom the label declutter measures boxes at, quantized.
   *
   *  Separate from ``setViewStateSnapshot``, which only fires on a forced
   *  snapshot or while selection chrome is up -- it exists to project that
   *  overlay, not to track the camera. Reading it for the labels left them
   *  measured at the default zoom of 1 while a large graph had fitted to
   *  something far below that, so nothing appeared to collide and every label
   *  drew: the smear the declutter exists to remove.
   *
   *  Quantized before it reaches state, so panning and fine zooming do not
   *  re-render, and the label layer only rebuilds on an eighth-step. */
  setLabelZoom: Dispatch<SetStateAction<number>>;
  setViewportLabelBounds: Dispatch<SetStateAction<ViewportBounds | null>>;
  /** Debounced visible-bounds feed for the draw-time node budget. Unlike the
   *  supplemental/label bounds this updates at EVERY zoom level -- the budget
   *  applies to the overview too. */
  setDrawViewportBounds: Dispatch<SetStateAction<ViewportBounds | null>>;
}

export function useBinaryGpuViewSync(params: UseBinaryGpuViewSyncParams) {
  const {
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
  } = params;

  const sizeRef = useLatest(size);
  const localEdgeDetailEnabledRef = useRef(
    renderViewStateForViewport(0, null, null).localEdgeDetailEnabled,
  );
  const supplementalViewportBoundsRef = useRef<ViewportBounds | null>(null);
  const viewportLabelDebounceRef = useRef<number | null>(null);
  const viewportLabelBoundsRef = useRef<ViewportBounds | null>(null);
  const drawBoundsDebounceRef = useRef<number | null>(null);
  const drawBoundsRef = useRef<ViewportBounds | null>(null);

  const syncViewDerivedState = useCallback(
    (nextViewState: ViewState, nextSize: Size, forceSnapshot = false) => {
      const nextBounds =
        nextSize.width > 1 && nextSize.height > 1
          ? viewportBoundsFromState(nextViewState, nextSize)
          : null;
      const nextRenderViewState = renderViewStateForViewport(
        nextViewState.zoom,
        nextBounds,
        sceneRef.current.bounds,
        localEdgeDetailEnabledRef.current,
      );
      localEdgeDetailEnabledRef.current =
        nextRenderViewState.localEdgeDetailEnabled;
      setRenderViewState((previous) =>
        renderViewStatesEqual(previous, nextRenderViewState)
          ? previous
          : nextRenderViewState,
      );
      if (nextBounds) {
        const nextSupplementalBounds =
          nextRenderViewState.localEdgeDetailEnabled ? nextBounds : null;
        if (
          !viewportBoundsEqual(
            supplementalViewportBoundsRef.current,
            nextSupplementalBounds,
          )
        ) {
          supplementalViewportBoundsRef.current = nextSupplementalBounds;
          setSupplementalViewportBounds(nextSupplementalBounds);
        }
      } else if (supplementalViewportBoundsRef.current !== null) {
        supplementalViewportBoundsRef.current = null;
        setSupplementalViewportBounds(null);
      }
      if (forceSnapshot || selectionChromeRef.current) {
        setViewStateSnapshot(nextViewState);
      }
      const nextLabelZoom = quantizeLabelZoom(nextViewState.zoom);
      setLabelZoom((previous) =>
        previous === nextLabelZoom ? previous : nextLabelZoom,
      );
      // Draw-budget bounds: debounced so pans/zooms re-budget once the user
      // pauses. Until the first commit lands, the budget applies graph-wide
      // (null bounds), so there is no unbudgeted flash on load either way.
      if (drawBoundsDebounceRef.current != null) {
        window.clearTimeout(drawBoundsDebounceRef.current);
        drawBoundsDebounceRef.current = null;
      }
      const commitDrawBounds = () => {
        // Never swap the budgeted scene mid-node-drag: a swap remaps buffer
        // indices while DragState still holds the old ones, so the wrong node
        // would move. Reschedule until the drag ends.
        if (draggingNodeRef.current) {
          drawBoundsDebounceRef.current = window.setTimeout(() => {
            drawBoundsDebounceRef.current = null;
            commitDrawBounds();
          }, VIEWPORT_REFETCH_DEBOUNCE_MS);
          return;
        }
        const currentSize = sizeRef.current;
        if (currentSize.width <= 1 || currentSize.height <= 1) return;
        const bounds = viewportBoundsFromState(
          viewStateRef.current,
          currentSize,
        );
        if (viewportBoundsEqual(drawBoundsRef.current, bounds)) return;
        drawBoundsRef.current = bounds;
        setDrawViewportBounds(bounds);
      };
      if (forceSnapshot) {
        commitDrawBounds();
      } else {
        drawBoundsDebounceRef.current = window.setTimeout(() => {
          drawBoundsDebounceRef.current = null;
          commitDrawBounds();
        }, VIEWPORT_REFETCH_DEBOUNCE_MS);
      }
      // Label bounds are tracked at every zoom now. They are a preference for
      // what is on screen, not a gate on whether names are drawn at all.
      if (nextSize.width <= 1 || nextSize.height <= 1) {
        if (viewportLabelDebounceRef.current != null) {
          window.clearTimeout(viewportLabelDebounceRef.current);
          viewportLabelDebounceRef.current = null;
        }
        if (viewportLabelBoundsRef.current !== null) {
          viewportLabelBoundsRef.current = null;
          setViewportLabelBounds(null);
        }
        return;
      }
      if (viewportLabelDebounceRef.current != null) {
        window.clearTimeout(viewportLabelDebounceRef.current);
      }
      viewportLabelDebounceRef.current = window.setTimeout(
        () => {
          viewportLabelDebounceRef.current = null;
          const nextBounds = viewportBoundsFromState(
            viewStateRef.current,
            sizeRef.current,
          );
          if (viewportBoundsEqual(viewportLabelBoundsRef.current, nextBounds))
            return;
          viewportLabelBoundsRef.current = nextBounds;
          setViewportLabelBounds(nextBounds);
        },
        forceSnapshot ? 0 : VIEWPORT_LABEL_REFRESH_DEBOUNCE_MS,
      );
    },
    [
      sceneRef,
      selectionChromeRef,
      draggingNodeRef,
      sizeRef,
      setRenderViewState,
      setSupplementalViewportBounds,
      setViewStateSnapshot,
      setLabelZoom,
      setViewportLabelBounds,
      setDrawViewportBounds,
      viewStateRef,
    ],
  );

  // Debounced viewport-bounds emit for viewport-streamed windowing. Refs keep
  // handleViewStateChange identity stable (deck.gl re-binds on churn).
  const onViewportChangeRef = useLatest(onViewportChange);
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
      const bounds = viewportBoundsFromState(currentViewState, currentSize);
      emit({
        bounds,
        zoom: currentViewState.zoom,
        localDetail: localEdgeDetailEnabledRef.current,
      });
    }, VIEWPORT_REFETCH_DEBOUNCE_MS);
  }, [onViewportChangeRef, sizeRef, viewStateRef]);
  useEffect(() => {
    return () => {
      if (viewportDebounceRef.current != null) {
        window.clearTimeout(viewportDebounceRef.current);
      }
      if (viewportLabelDebounceRef.current != null) {
        window.clearTimeout(viewportLabelDebounceRef.current);
      }
      if (drawBoundsDebounceRef.current != null) {
        window.clearTimeout(drawBoundsDebounceRef.current);
      }
    };
  }, []);

  const applyViewState = useCallback(
    (nextViewState: ViewState, forceSnapshot = false, emitViewport = true) => {
      viewStateRef.current = nextViewState;
      syncViewDerivedState(nextViewState, size, forceSnapshot);
      deckRef.current?.setProps({ initialViewState: nextViewState });
      if (emitViewport) emitViewportBounds();
    },
    [emitViewportBounds, size, syncViewDerivedState, viewStateRef, deckRef],
  );

  const handleViewStateChange = useCallback(
    ({
      viewState: nextViewState,
    }: ViewStateChangeParameters<OrthographicViewState>) => {
      const normalized = normalizeViewState(nextViewState);
      viewStateRef.current = normalized;
      syncViewDerivedState(normalized, size);
      emitViewportBounds();
    },
    [emitViewportBounds, size, syncViewDerivedState, viewStateRef],
  );

  const getCursor = useCallback(
    ({
      isDragging,
      isHovering,
    }: {
      isDragging: boolean;
      isHovering: boolean;
    }) =>
      lassoStateRef.current
        ? "crosshair"
        : lassoModeRef.current
          ? "crosshair"
          : draggingNodeRef.current || isDragging
            ? "grabbing"
            : isHovering
              ? "pointer"
              : "grab",
    [lassoModeRef, lassoStateRef, draggingNodeRef],
  );

  const controllerOptions = useMemo(
    () => ({
      dragPan: !lassoActive,
      scrollZoom: false,
      doubleClickZoom: true,
    }),
    [lassoActive],
  );

  return {
    syncViewDerivedState,
    applyViewState,
    handleViewStateChange,
    getCursor,
    controllerOptions,
  };
}
