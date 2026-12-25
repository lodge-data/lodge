import { useCallback } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import type {
  FocusTunnelMode,
  GraphNodePositionSnapshot,
  GraphUiSnapshot,
} from "./compact-ontology-pane-types";
import { nodeGpuPosition } from "./network-gpu-scene";
import type { GraphNode, NetworkCanvasGroupAction } from "./types";
import type { NetworkData } from "./useNetworkData";

interface UseGraphSnapshotsParams {
  getNodeById: (nodeId: string) => GraphNode | undefined;
  canvasPositionByIdRef: MutableRefObject<Map<string, [number, number]>>;
  hiddenNodes: Set<string>;
  selectedNodeId: string | null;
  focusTunnelMode: FocusTunnelMode;
  pathOnly: boolean;
  highlightedPath: string[];
  highlightedNodeIds: string[];
  setHiddenNodes: Dispatch<SetStateAction<Set<string>>>;
  setSelectedGroupNodeIds: Dispatch<SetStateAction<string[]>>;
  setSelectedNodeId: Dispatch<SetStateAction<string | null>>;
  setFocusTunnelMode: Dispatch<SetStateAction<FocusTunnelMode>>;
  setPathSource: Dispatch<SetStateAction<{ id: string; label: string } | null>>;
  setCanvasGroupAction: Dispatch<
    SetStateAction<NetworkCanvasGroupAction | null>
  >;
  setGraphUndoHistory: Dispatch<SetStateAction<GraphUiSnapshot[]>>;
  setGraphRedoHistory: Dispatch<SetStateAction<GraphUiSnapshot[]>>;
  nextCanvasActionId: () => number;
  selectNode: NetworkData["selectNode"];
  clearSelection: NetworkData["clearSelection"];
  clearPath: NetworkData["clearPath"];
  clearNodeHighlights: NetworkData["clearNodeHighlights"];
  highlightPath: NetworkData["highlightPath"];
  highlightNodes: NetworkData["highlightNodes"];
  setPathOnlyView: NetworkData["setPathOnlyView"];
}

export function useGraphSnapshots(params: UseGraphSnapshotsParams) {
  const {
    getNodeById,
    canvasPositionByIdRef,
    hiddenNodes,
    selectedNodeId,
    focusTunnelMode,
    pathOnly,
    highlightedPath,
    highlightedNodeIds,
    setHiddenNodes,
    setSelectedGroupNodeIds,
    setSelectedNodeId,
    setFocusTunnelMode,
    setPathSource,
    setCanvasGroupAction,
    setGraphUndoHistory,
    setGraphRedoHistory,
    nextCanvasActionId,
    selectNode,
    clearSelection,
    clearPath,
    clearNodeHighlights,
    highlightPath,
    highlightNodes,
    setPathOnlyView,
  } = params;

  const captureNodePositions = useCallback(
    (nodeIds: string[]) =>
      nodeIds.flatMap((nodeId) => {
        const cached = canvasPositionByIdRef.current.get(nodeId);
        if (cached) return [{ nodeId, position: cached }];
        const node = getNodeById(nodeId);
        if (!node) return [];
        const position = nodeGpuPosition(node);
        return position ? [{ nodeId, position }] : [];
      }),
    [canvasPositionByIdRef, getNodeById],
  );

  const makeGraphSnapshot = useCallback(
    (
      positionNodeIds: string[] = [],
      nodePositions?: GraphNodePositionSnapshot,
    ): GraphUiSnapshot => ({
      hiddenNodeIds: [...hiddenNodes],
      selectedNodeId,
      focusTunnelMode,
      pathOnly,
      highlightedPath,
      highlightedNodeIds,
      nodePositions:
        nodePositions ??
        (positionNodeIds.length > 0
          ? captureNodePositions(positionNodeIds)
          : undefined),
    }),
    [
      captureNodePositions,
      focusTunnelMode,
      hiddenNodes,
      highlightedNodeIds,
      highlightedPath,
      pathOnly,
      selectedNodeId,
    ],
  );

  const recordGraphChange = useCallback(
    (
      positionNodeIds: string[] = [],
      nodePositions?: GraphNodePositionSnapshot,
    ) => {
      const snapshot = makeGraphSnapshot(positionNodeIds, nodePositions);
      setGraphUndoHistory((history) => [...history, snapshot]);
      setGraphRedoHistory([]);
    },
    [makeGraphSnapshot, setGraphRedoHistory, setGraphUndoHistory],
  );

  const restoreGraphSnapshot = useCallback(
    async (snapshot: GraphUiSnapshot) => {
      setHiddenNodes(new Set(snapshot.hiddenNodeIds));
      setSelectedGroupNodeIds([]);
      setSelectedNodeId(snapshot.selectedNodeId);
      setFocusTunnelMode(snapshot.focusTunnelMode);
      setPathOnlyView(snapshot.pathOnly);
      setPathSource(null);
      if (snapshot.nodePositions && snapshot.nodePositions.length > 0) {
        for (const item of snapshot.nodePositions) {
          canvasPositionByIdRef.current.set(item.nodeId, item.position);
        }
        setCanvasGroupAction({
          id: nextCanvasActionId(),
          type: "restore_positions",
          nodeIds: snapshot.nodePositions.map((item) => item.nodeId),
          positions: snapshot.nodePositions,
        });
      }

      if (snapshot.selectedNodeId) {
        void selectNode(snapshot.selectedNodeId);
      } else {
        clearSelection();
      }

      clearPath();
      clearNodeHighlights();
      if (snapshot.highlightedPath.length >= 2) {
        await highlightPath({ entity_ids: snapshot.highlightedPath });
      } else if (snapshot.highlightedNodeIds.length > 0) {
        await highlightNodes({ entity_ids: snapshot.highlightedNodeIds });
      }
    },
    [
      canvasPositionByIdRef,
      clearNodeHighlights,
      clearPath,
      clearSelection,
      highlightNodes,
      highlightPath,
      nextCanvasActionId,
      selectNode,
      setCanvasGroupAction,
      setFocusTunnelMode,
      setHiddenNodes,
      setPathOnlyView,
      setPathSource,
      setSelectedGroupNodeIds,
      setSelectedNodeId,
    ],
  );

  const handleUndoGraphChange = useCallback(() => {
    setGraphUndoHistory((previous) => {
      const snapshot = previous.at(-1);
      if (!snapshot) return previous;
      setGraphRedoHistory((redo) => [
        makeGraphSnapshot(
          snapshot.nodePositions?.map((item) => item.nodeId) ?? [],
        ),
        ...redo,
      ]);
      void restoreGraphSnapshot(snapshot);
      return previous.slice(0, -1);
    });
  }, [
    makeGraphSnapshot,
    restoreGraphSnapshot,
    setGraphRedoHistory,
    setGraphUndoHistory,
  ]);

  const handleRedoGraphChange = useCallback(() => {
    setGraphRedoHistory((previous) => {
      const [snapshot, ...rest] = previous;
      if (!snapshot) return previous;
      setGraphUndoHistory((history) => [
        ...history,
        makeGraphSnapshot(
          snapshot.nodePositions?.map((item) => item.nodeId) ?? [],
        ),
      ]);
      void restoreGraphSnapshot(snapshot);
      return rest;
    });
  }, [
    makeGraphSnapshot,
    restoreGraphSnapshot,
    setGraphRedoHistory,
    setGraphUndoHistory,
  ]);

  const handleNodePositionsCommit = useCallback(
    (before: GraphNodePositionSnapshot, after: GraphNodePositionSnapshot) => {
      for (const item of before) {
        canvasPositionByIdRef.current.set(item.nodeId, item.position);
      }
      recordGraphChange([], before);
      for (const item of after) {
        canvasPositionByIdRef.current.set(item.nodeId, item.position);
      }
    },
    [canvasPositionByIdRef, recordGraphChange],
  );

  const handleTogglePathOnly = useCallback(() => {
    recordGraphChange();
    setPathOnlyView(!pathOnly);
  }, [pathOnly, recordGraphChange, setPathOnlyView]);

  const handleClearPath = useCallback(() => {
    recordGraphChange();
    clearPath();
  }, [clearPath, recordGraphChange]);

  const handleToggleFocusTunnel = useCallback(() => {
    const nextMode =
      focusTunnelMode === "off"
        ? "one-hop"
        : focusTunnelMode === "one-hop"
          ? "path"
          : "off";
    recordGraphChange();
    setFocusTunnelMode(nextMode);
  }, [focusTunnelMode, recordGraphChange, setFocusTunnelMode]);

  return {
    recordGraphChange,
    handleUndoGraphChange,
    handleRedoGraphChange,
    handleNodePositionsCommit,
    handleTogglePathOnly,
    handleClearPath,
    handleToggleFocusTunnel,
  };
}
