import { useCallback, useEffect, useRef } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import type { Deck, Layer, OrthographicView } from "@deck.gl/core";
import { useLatest } from "@/hooks/useLatest";
import {
  createEdgeArrowLayer,
  createEdgeLayer,
  createLabelLayer,
  createNodeLayer,
  EDGE_ARROW_LAYER_ID,
  EDGE_LAYER_ID,
  LABEL_LAYER_ID,
  NODE_LAYER_ID,
  type GraphLabelDatum,
} from "@lodge-labs/gpu-graph";
import type { BinaryGpuScene } from "./binaryGpuScene";
import {
  pinGraphNodePosition,
  unscaleGpuGraphPosition,
} from "./network-gpu-scene";
import type { GraphNode } from "./types";

interface UseBinaryGpuWorldPositionsParams {
  scene: BinaryGpuScene;
  sceneRef: MutableRefObject<BinaryGpuScene>;
  sceneEdgeArrowLenRef: MutableRefObject<number>;
  deckRef: MutableRefObject<Deck<OrthographicView> | null>;
  baseLayersRef: MutableRefObject<Layer[]>;
  getGraphNodeById: (id: string) => GraphNode | undefined;
  labelsForNodePositions: (
    nodePositions: Float32Array,
  ) => GraphLabelDatum[];
  onLayoutDirtyChange?: (dirty: boolean) => void;
  setCommittedPositionOverrides: Dispatch<
    SetStateAction<Map<string, [number, number]>>
  >;
}

export function useBinaryGpuWorldPositions(
  params: UseBinaryGpuWorldPositionsParams,
) {
  const {
    scene,
    sceneRef,
    sceneEdgeArrowLenRef,
    deckRef,
    baseLayersRef,
    getGraphNodeById,
    labelsForNodePositions,
    onLayoutDirtyChange,
    setCommittedPositionOverrides,
  } = params;

  const onLayoutDirtyChangeRef = useLatest(onLayoutDirtyChange);
  const baselineScenePositionsRef = useRef<{
    scene: BinaryGpuScene;
    positions: Map<number, [number, number]>;
  } | null>(null);
  const dirtyNodeIndicesRef = useRef<Set<number>>(new Set());
  const refreshFrameRef = useRef<number | null>(null);

  useEffect(() => {
    baselineScenePositionsRef.current = { scene, positions: new Map() };
    dirtyNodeIndicesRef.current.clear();
    onLayoutDirtyChangeRef.current?.(false);
  }, [onLayoutDirtyChangeRef, scene]);

  const scheduleSceneRefresh = useCallback(() => {
    if (refreshFrameRef.current !== null) return;
    refreshFrameRef.current = window.requestAnimationFrame(() => {
      refreshFrameRef.current = null;
      deckRef.current?.redraw();
    });
  }, [deckRef]);

  useEffect(
    () => () => {
      if (refreshFrameRef.current !== null) {
        window.cancelAnimationFrame(refreshFrameRef.current);
      }
    },
    [],
  );

  const applyWorldUpdates = useCallback(
    (
      updates: Array<{
        nodeId: string;
        nodeIndex: number;
        world: [number, number];
      }>,
    ) => {
      if (updates.length === 0) return;
      const currentScene = sceneRef.current;
      const liveNodePositions = new Float32Array(currentScene.nodePositions);
      const liveEdgeSourcePositions = new Float32Array(
        currentScene.edgeSourcePositions,
      );
      const liveEdgeTargetPositions = new Float32Array(
        currentScene.edgeTargetPositions,
      );
      const updateByNodeIndex = new Map<number, [number, number]>();
      const baseline = baselineScenePositionsRef.current;
      const dirtyNodeIndices = dirtyNodeIndicesRef.current;
      const wasDirty = dirtyNodeIndices.size > 0;
      const committedUpdates: Array<{
        nodeId: string;
        position: [number, number];
      }> = [];
      for (const update of updates) {
        updateByNodeIndex.set(update.nodeIndex, update.world);
        const positionOffset = update.nodeIndex * 3;
        const previousWorld: [number, number] = [
          currentScene.nodePositions[positionOffset] ?? 0,
          currentScene.nodePositions[positionOffset + 1] ?? 0,
        ];
        if (
          baseline?.scene === currentScene &&
          !baseline.positions.has(update.nodeIndex)
        ) {
          baseline.positions.set(update.nodeIndex, previousWorld);
        }
        currentScene.nodePositions[positionOffset] = update.world[0];
        currentScene.nodePositions[positionOffset + 1] = update.world[1];
        currentScene.nodePositions[positionOffset + 2] = 0;
        liveNodePositions[positionOffset] = update.world[0];
        liveNodePositions[positionOffset + 1] = update.world[1];
        liveNodePositions[positionOffset + 2] = 0;
        const baselinePosition = baseline?.positions.get(update.nodeIndex);
        if (
          baselinePosition &&
          baselinePosition[0] === update.world[0] &&
          baselinePosition[1] === update.world[1]
        ) {
          dirtyNodeIndices.delete(update.nodeIndex);
        } else {
          dirtyNodeIndices.add(update.nodeIndex);
        }
        const node = getGraphNodeById(update.nodeId);
        const unscaledPosition = unscaleGpuGraphPosition(
          update.world,
          currentScene.spacing,
        );
        committedUpdates.push({
          nodeId: update.nodeId,
          position: unscaledPosition,
        });
        if (node) {
          pinGraphNodePosition(node, unscaledPosition);
        }
      }
      for (
        let edgeIndex = 0;
        edgeIndex < currentScene.edgeWidths.length;
        edgeIndex += 1
      ) {
        const edgeOffset = edgeIndex * 3;
        const sourceWorld = updateByNodeIndex.get(
          currentScene.edgeSourceNodeIndices[edgeIndex],
        );
        if (sourceWorld) {
          liveEdgeSourcePositions[edgeOffset] = sourceWorld[0];
          liveEdgeSourcePositions[edgeOffset + 1] = sourceWorld[1];
          liveEdgeSourcePositions[edgeOffset + 2] = 0;
        }
        const targetWorld = updateByNodeIndex.get(
          currentScene.edgeTargetNodeIndices[edgeIndex],
        );
        if (targetWorld) {
          liveEdgeTargetPositions[edgeOffset] = targetWorld[0];
          liveEdgeTargetPositions[edgeOffset + 1] = targetWorld[1];
          liveEdgeTargetPositions[edgeOffset + 2] = 0;
        }
      }
      currentScene.edgeSourcePositions.set(liveEdgeSourcePositions);
      currentScene.edgeTargetPositions.set(liveEdgeTargetPositions);
      const liveLabels = labelsForNodePositions(liveNodePositions);
      const layers = baseLayersRef.current.map((layer) =>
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
      );
      baseLayersRef.current = layers;
      deckRef.current?.setProps({
        layers,
      });
      if (!wasDirty && dirtyNodeIndices.size > 0) {
        onLayoutDirtyChangeRef.current?.(true);
      } else if (wasDirty && dirtyNodeIndices.size === 0) {
        onLayoutDirtyChangeRef.current?.(false);
      }
      scheduleSceneRefresh();
      if (committedUpdates.length > 0) {
        setCommittedPositionOverrides((current) => {
          const next = new Map(current);
          for (const update of committedUpdates) {
            next.set(update.nodeId, update.position);
          }
          return next;
        });
      }
    },
    [
      getGraphNodeById,
      labelsForNodePositions,
      onLayoutDirtyChangeRef,
      sceneRef,
      sceneEdgeArrowLenRef,
      scheduleSceneRefresh,
      baseLayersRef,
      deckRef,
      setCommittedPositionOverrides,
    ],
  );

  const resetAllWorldPositions = useCallback(() => {
    const currentScene = sceneRef.current;
    const baseline = baselineScenePositionsRef.current;
    if (!baseline || baseline.scene !== currentScene) return;
    const dirtyNodeIndices = dirtyNodeIndicesRef.current;
    if (dirtyNodeIndices.size === 0) return;

    const liveNodePositions = new Float32Array(currentScene.nodePositions);
    const liveEdgeSourcePositions = new Float32Array(
      currentScene.edgeSourcePositions.length,
    );
    const liveEdgeTargetPositions = new Float32Array(
      currentScene.edgeTargetPositions.length,
    );
    liveEdgeSourcePositions.set(currentScene.edgeSourcePositions);
    liveEdgeTargetPositions.set(currentScene.edgeTargetPositions);
    for (const nodeIndex of dirtyNodeIndices) {
      const baselinePosition = baseline.positions.get(nodeIndex);
      if (!baselinePosition) continue;
      const positionOffset = nodeIndex * 3;
      liveNodePositions[positionOffset] = baselinePosition[0];
      liveNodePositions[positionOffset + 1] = baselinePosition[1];
      liveNodePositions[positionOffset + 2] = 0;
    }
    currentScene.nodePositions.set(liveNodePositions);
    const resetNodeIds: string[] = [];
    for (
      let edgeIndex = 0;
      edgeIndex < currentScene.edgeWidths.length;
      edgeIndex += 1
    ) {
      const sourceIndex = currentScene.edgeSourceNodeIndices[edgeIndex];
      const targetIndex = currentScene.edgeTargetNodeIndices[edgeIndex];
      if (
        !dirtyNodeIndices.has(sourceIndex) &&
        !dirtyNodeIndices.has(targetIndex)
      ) {
        continue;
      }
      const edgeOffset = edgeIndex * 3;
      const sourceOffset = sourceIndex * 3;
      const targetOffset = targetIndex * 3;
      liveEdgeSourcePositions[edgeOffset] = liveNodePositions[sourceOffset];
      liveEdgeSourcePositions[edgeOffset + 1] =
        liveNodePositions[sourceOffset + 1];
      liveEdgeSourcePositions[edgeOffset + 2] = 0;
      liveEdgeTargetPositions[edgeOffset] = liveNodePositions[targetOffset];
      liveEdgeTargetPositions[edgeOffset + 1] =
        liveNodePositions[targetOffset + 1];
      liveEdgeTargetPositions[edgeOffset + 2] = 0;
    }
    for (const nodeIndex of dirtyNodeIndices) {
      resetNodeIds.push(currentScene.getNodeId(nodeIndex));
    }
    currentScene.edgeSourcePositions.set(liveEdgeSourcePositions);
    currentScene.edgeTargetPositions.set(liveEdgeTargetPositions);
    const liveLabels = labelsForNodePositions(liveNodePositions);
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
    dirtyNodeIndices.clear();
    baseline.positions.clear();
    onLayoutDirtyChangeRef.current?.(false);
    scheduleSceneRefresh();
    if (resetNodeIds.length > 0) {
      setCommittedPositionOverrides((current) => {
        const next = new Map(current);
        for (const nodeId of resetNodeIds) next.delete(nodeId);
        return next;
      });
    }
  }, [
    labelsForNodePositions,
    onLayoutDirtyChangeRef,
    sceneRef,
    sceneEdgeArrowLenRef,
    scheduleSceneRefresh,
    baseLayersRef,
    deckRef,
    setCommittedPositionOverrides,
  ]);

  return { applyWorldUpdates, resetAllWorldPositions, scheduleSceneRefresh };
}
