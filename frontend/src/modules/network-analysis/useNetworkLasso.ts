import { useCallback, useState } from "react";
import type { MutableRefObject } from "react";
import type { ForceGraphMethods } from "react-force-graph-2d";
import { useLatest } from "@/hooks/useLatest";
import {
  LASSO_POINT_SPACING_PX,
  LASSO_SNAP_PX,
  MIN_LASSO_SIZE_PX,
  NODE_PICKING_RADIUS_PX,
  lassoSelectNodeIds,
  lassoSpanPx,
  pointDistance,
  shouldStartLasso,
  type LassoCandidate,
  type ScreenPoint,
} from "@lodge-labs/gpu-graph";
import type { ForceGraphNode } from "./network-canvas-types";
import type { GraphNode } from "./types";

interface LassoDragState {
  pointerId: number;
  points: ScreenPoint[];
}

interface UseNetworkLassoParams {
  containerRef: MutableRefObject<HTMLDivElement | null>;
  graphRef: MutableRefObject<ForceGraphMethods | undefined>;
  nodesRef: MutableRefObject<GraphNode[]>;
  hiddenIdsRef: MutableRefObject<ReadonlySet<string> | undefined>;
  isNodeVisibleRef: MutableRefObject<(node: ForceGraphNode) => boolean>;
  lassoJustEndedRef: MutableRefObject<number>;
  lassoMode: boolean;
  onGroupSelectionChange?: (nodeIds: string[]) => void;
}

export function useNetworkLasso(params: UseNetworkLassoParams) {
  const {
    containerRef,
    graphRef,
    nodesRef,
    hiddenIdsRef,
    isNodeVisibleRef,
    lassoJustEndedRef,
    lassoMode,
    onGroupSelectionChange,
  } = params;

  const [lassoState, setLassoState] = useState<LassoDragState | null>(null);
  const lassoModeRef = useLatest(lassoMode);
  const lassoStateRef = useLatest(lassoState);
  const onGroupSelectionChangeRef = useLatest(onGroupSelectionChange);

  // --- Freehand lasso selection (canvas-2d path) ---
  //
  // react-force-graph owns pointer events for pan/zoom, so the lasso is captured
  // on the wrapping container: a background press with the lasso toggle on (or
  // Shift held) draws a polygon, pan is disabled for the gesture (``lassoActive``
  // -> ``enablePanInteraction={false}``), and the release hit-tests every node's
  // projected position against the polygon. Mirrors ``BinaryGpuNetworkCanvas`` so
  // the two renderers select identically.

  const screenPointFromEvent = useCallback(
    (event: React.PointerEvent): ScreenPoint | null => {
      const rect = containerRef.current?.getBoundingClientRect();
      if (!rect) return null;
      return [event.clientX - rect.left, event.clientY - rect.top];
    },
    [containerRef],
  );

  // True when a press at screen (sx, sy) lands on a currently-drawn node, so a
  // lasso/Shift drag that starts on a node defers to node drag/click. Only drawn
  // (visible) nodes are pickable; a culled node cannot be pressed.
  const pressLandsOnNode = useCallback(
    (sx: number, sy: number): boolean => {
      const graph = graphRef.current;
      if (!graph) return false;
      for (const node of nodesRef.current) {
        const nx = node.x;
        const ny = node.y;
        if (nx == null || ny == null) continue;
        const id = node.id != null ? String(node.id) : "";
        if (hiddenIdsRef.current?.has(id)) continue;
        if (!isNodeVisibleRef.current(node as ForceGraphNode)) continue;
        const screen = graph.graph2ScreenCoords(nx, ny);
        const radius = Math.sqrt(node.val ?? 4) * 2 + NODE_PICKING_RADIUS_PX;
        if (pointDistance([screen.x, screen.y], [sx, sy]) <= radius)
          return true;
      }
      return false;
    },
    [nodesRef, hiddenIdsRef, isNodeVisibleRef, graphRef],
  );

  const handleLassoPointerDown = useCallback(
    (event: React.PointerEvent) => {
      if (event.button !== 0) return;
      const point = screenPointFromEvent(event);
      if (!point) return;
      const onNode = pressLandsOnNode(point[0], point[1]);
      if (
        !shouldStartLasso({
          onNode,
          lassoMode: lassoModeRef.current,
          shiftKey: event.shiftKey,
          button: event.button,
        })
      ) {
        return;
      }
      // Prevent the browser text-selection drag and steal subsequent moves from
      // force-graph's pan handler via pointer capture.
      event.preventDefault();
      containerRef.current?.setPointerCapture(event.pointerId);
      setLassoState({ pointerId: event.pointerId, points: [point] });
    },
    [screenPointFromEvent, pressLandsOnNode, lassoModeRef, containerRef],
  );

  const handleLassoPointerMove = useCallback(
    (event: React.PointerEvent) => {
      const current = lassoStateRef.current;
      if (!current || current.pointerId !== event.pointerId) return;
      const point = screenPointFromEvent(event);
      if (!point) return;
      const last = current.points[current.points.length - 1];
      // Bound the vertex list during a fast drag: skip sub-spacing moves.
      if (pointDistance(point, last) < LASSO_POINT_SPACING_PX) return;
      setLassoState({
        pointerId: current.pointerId,
        points: [...current.points, point],
      });
    },
    [lassoStateRef, screenPointFromEvent],
  );

  const handleLassoPointerUp = useCallback(
    (event: React.PointerEvent) => {
      const current = lassoStateRef.current;
      if (!current || current.pointerId !== event.pointerId) return;
      containerRef.current?.releasePointerCapture(event.pointerId);
      const point = screenPointFromEvent(event);
      const points = point ? [...current.points, point] : current.points;
      setLassoState(null);
      // Suppress the trailing background click so it does not clear the fresh
      // selection (see ``handleWrapperClick``).
      lassoJustEndedRef.current = performance.now();
      // A too-small loop is a mis-click, not a lasso: leave the selection intact.
      if (lassoSpanPx(points) < MIN_LASSO_SIZE_PX) return;
      const graph = graphRef.current;
      if (!graph) return;
      // Hit-test the FULL node set (not just the LOD-drawn subset): a node culled
      // from drawing is still selectable if the operator lassos its position.
      const candidates: LassoCandidate[] = [];
      for (const node of nodesRef.current) {
        const nx = node.x;
        const ny = node.y;
        if (nx == null || ny == null) continue;
        const id = node.id != null ? String(node.id) : "";
        const screen = graph.graph2ScreenCoords(nx, ny);
        candidates.push({ id, screen: [screen.x, screen.y] });
      }
      const ids = lassoSelectNodeIds(candidates, points, {
        snapPx: LASSO_SNAP_PX,
        hiddenIds: hiddenIdsRef.current ?? undefined,
      });
      onGroupSelectionChangeRef.current?.(ids);
    },
    [
      lassoStateRef,
      screenPointFromEvent,
      nodesRef,
      hiddenIdsRef,
      onGroupSelectionChangeRef,
      containerRef,
      graphRef,
      lassoJustEndedRef,
    ],
  );

  return {
    lassoState,
    handleLassoPointerDown,
    handleLassoPointerMove,
    handleLassoPointerUp,
  };
}
