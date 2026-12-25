import { useEffect, useRef } from "react";
import type { MutableRefObject } from "react";
import { useLatest } from "@/hooks/useLatest";
import {
  scaleGpuGraphPosition,
  type Size,
} from "@lodge-labs/gpu-graph";
import type { BinaryGpuScene } from "./binaryGpuScene";
import type { LassoState } from "./binary-gpu-canvas-types";
import type { NetworkCanvasGroupAction } from "./types";
import type { NetworkRenderStats } from "./BinaryGpuNetworkCanvas";

interface SupplementalStats {
  total: number;
  rendered: number;
  hiddenByFilter: number;
  hiddenByLod: number;
  hiddenByViewport: number;
}

interface UseBinaryGpuCanvasEffectsParams {
  scene: BinaryGpuScene;
  activeSupplementalEdgeData: SupplementalStats;
  onRenderStatsChange?: (stats: NetworkRenderStats) => void;
  groupAction?: NetworkCanvasGroupAction | null;
  sceneRef: MutableRefObject<BinaryGpuScene>;
  getNodeIndexById: (id: string) => number | undefined;
  applyWorldUpdates: (
    updates: Array<{
      nodeId: string;
      nodeIndex: number;
      world: [number, number];
    }>,
  ) => void;
  resetAllWorldPositions: () => void;
  baselinePositionsRef: MutableRefObject<{
    nodes: unknown[];
    positions: Map<string, [number, number]>;
  } | null>;
  containerRef: MutableRefObject<HTMLDivElement | null>;
  setSize: (size: Size) => void;
  setLassoState: (state: LassoState | null) => void;
  onGroupSelectionChangeRef: MutableRefObject<
    ((nodeIds: string[]) => void) | undefined
  >;
  onBackgroundClickRef: MutableRefObject<(() => void) | undefined>;
}

export function useBinaryGpuCanvasEffects(
  params: UseBinaryGpuCanvasEffectsParams,
) {
  const {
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
  } = params;

  const onRenderStatsChangeRef = useLatest(onRenderStatsChange);
  const lastRenderStatsRef = useRef<NetworkRenderStats | null>(null);

  useEffect(() => {
    const nextStats: NetworkRenderStats = {
      loadedNodes: scene.nodeStats.total,
      visibleNodes: scene.nodeStats.visible,
      loadedEdges: scene.edgeStats.total + activeSupplementalEdgeData.total,
      renderedEdges:
        scene.edgeStats.rendered + activeSupplementalEdgeData.rendered,
      hiddenNodesByFilter: scene.nodeStats.hiddenByFilter,
      hiddenEdgesByFilter:
        scene.edgeStats.hiddenByFilter +
        activeSupplementalEdgeData.hiddenByFilter,
      hiddenEdgesByLod:
        scene.edgeStats.hiddenByLod +
        activeSupplementalEdgeData.hiddenByLod +
        activeSupplementalEdgeData.hiddenByViewport,
    };
    const previous = lastRenderStatsRef.current;
    if (
      previous &&
      previous.loadedNodes === nextStats.loadedNodes &&
      previous.visibleNodes === nextStats.visibleNodes &&
      previous.loadedEdges === nextStats.loadedEdges &&
      previous.renderedEdges === nextStats.renderedEdges &&
      previous.hiddenNodesByFilter === nextStats.hiddenNodesByFilter &&
      previous.hiddenEdgesByFilter === nextStats.hiddenEdgesByFilter &&
      previous.hiddenEdgesByLod === nextStats.hiddenEdgesByLod
    ) {
      return;
    }
    lastRenderStatsRef.current = nextStats;
    onRenderStatsChangeRef.current?.(nextStats);
  }, [
    onRenderStatsChangeRef,
    scene.edgeStats.hiddenByFilter,
    scene.edgeStats.hiddenByLod,
    scene.edgeStats.rendered,
    scene.edgeStats.total,
    scene.nodeStats.hiddenByFilter,
    scene.nodeStats.total,
    scene.nodeStats.visible,
    activeSupplementalEdgeData.hiddenByFilter,
    activeSupplementalEdgeData.hiddenByLod,
    activeSupplementalEdgeData.hiddenByViewport,
    activeSupplementalEdgeData.rendered,
    activeSupplementalEdgeData.total,
  ]);

  const processedGroupActionIdRef = useRef<number | null>(null);

  useEffect(() => {
    if (!groupAction) return;
    if (processedGroupActionIdRef.current === groupAction.id) return;
    processedGroupActionIdRef.current = groupAction.id;
    if (
      groupAction.type !== "reset_positions" &&
      groupAction.nodeIds.length === 0
    ) {
      return;
    }
    const currentScene = sceneRef.current;
    if (
      groupAction.type === "reset_positions" &&
      groupAction.nodeIds.length === 0
    ) {
      const frame = window.requestAnimationFrame(resetAllWorldPositions);
      return () => window.cancelAnimationFrame(frame);
    }
    const targetIds =
      groupAction.type === "reset_positions"
        ? Array.from({ length: currentScene.nodeCount }, (_, index) =>
            currentScene.getNodeId(index),
          )
        : groupAction.nodeIds;
    const restorePositionById =
      groupAction.type === "restore_positions"
        ? new Map(
            groupAction.positions?.map((item) => [item.nodeId, item.position]),
          )
        : null;
    const selected = targetIds.flatMap((nodeId) => {
      const nodeIndex = getNodeIndexById(nodeId);
      if (nodeIndex == null) return [];
      const offset = nodeIndex * 3;
      const baseline = baselinePositionsRef.current?.positions.get(nodeId);
      const restored = restorePositionById?.get(nodeId);
      const world =
        groupAction.type === "restore_positions" && restored
          ? scaleGpuGraphPosition(
              restored,
              currentScene.spacing.center,
              currentScene.spacing.scale,
            )
          : groupAction.type === "reset_positions" && baseline
            ? scaleGpuGraphPosition(
                baseline,
                currentScene.spacing.center,
                currentScene.spacing.scale,
              )
            : ([
                currentScene.nodePositions[offset],
                currentScene.nodePositions[offset + 1],
              ] as [number, number]);
      return [
        {
          nodeId,
          nodeIndex,
          world,
        },
      ];
    });
    if (selected.length === 0) return;
    applyWorldUpdates(selected);
  }, [
    applyWorldUpdates,
    getNodeIndexById,
    groupAction,
    resetAllWorldPositions,
    sceneRef,
    baselinePositionsRef,
  ]);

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
  }, [containerRef, setSize]);

  useEffect(() => {
    function handleEscape(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      if (event.defaultPrevented) return;
      const active = document.activeElement;
      if (active instanceof HTMLElement && active.closest('[role="dialog"]')) {
        return;
      }
      setLassoState(null);
      onGroupSelectionChangeRef.current?.([]);
      onBackgroundClickRef.current?.();
    }
    window.addEventListener("keydown", handleEscape);
    return () => window.removeEventListener("keydown", handleEscape);
  }, [onBackgroundClickRef, onGroupSelectionChangeRef, setLassoState]);
}
