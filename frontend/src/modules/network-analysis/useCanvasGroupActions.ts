import { useCallback } from "react";
import type { Dispatch, SetStateAction } from "react";
import type { NetworkCanvasGroupAction } from "./types";

interface UseCanvasGroupActionsParams {
  actionNodeIds: string[];
  actionNodeSet: Set<string>;
  selectedNodeId: string | null;
  setSelectedGroupNodeIds: Dispatch<SetStateAction<string[]>>;
  setSelectedNodeId: Dispatch<SetStateAction<string | null>>;
  setHiddenNodes: Dispatch<SetStateAction<Set<string>>>;
  setCanvasGroupAction: Dispatch<
    SetStateAction<NetworkCanvasGroupAction | null>
  >;
  recordGraphChange: (
    positionNodeIds?: string[],
    nodePositions?: Array<{ nodeId: string; position: [number, number] }>,
  ) => void;
  nextCanvasActionId: () => number;
  clearSelection: () => void;
  hiddenNodeIdsExcept: (visibleNodeIds: ReadonlySet<string>) => Set<string>;
  getNeighbors: (nodeId: string) => ReadonlySet<string>;
}

export function useCanvasGroupActions(params: UseCanvasGroupActionsParams) {
  const {
    actionNodeIds,
    actionNodeSet,
    selectedNodeId,
    setSelectedGroupNodeIds,
    setSelectedNodeId,
    setHiddenNodes,
    setCanvasGroupAction,
    recordGraphChange,
    nextCanvasActionId,
    clearSelection,
    hiddenNodeIdsExcept,
    getNeighbors,
  } = params;

  const updateGroupSelection = useCallback(
    (nodeIds: string[]) => {
      const unique = Array.from(new Set(nodeIds));
      setSelectedGroupNodeIds((previous) => {
        const unchanged =
          previous.length === unique.length &&
          previous.every((id, index) => id === unique[index]);
        if (unchanged) return previous;
        return unique;
      });
    },
    [setSelectedGroupNodeIds],
  );

  const handleGroupSelectionChange = useCallback(
    (nodeIds: string[]) => {
      updateGroupSelection(nodeIds);
    },
    [updateGroupSelection],
  );

  const runCanvasGroupAction = useCallback(
    (type: NetworkCanvasGroupAction["type"]) => {
      if (actionNodeIds.length === 0) return;
      recordGraphChange(actionNodeIds);
      setCanvasGroupAction({
        id: nextCanvasActionId(),
        type,
        nodeIds: actionNodeIds,
      });
    },
    [
      actionNodeIds,
      nextCanvasActionId,
      recordGraphChange,
      setCanvasGroupAction,
    ],
  );

  const handleHideGroup = useCallback(() => {
    if (actionNodeIds.length === 0) return;
    recordGraphChange();
    setHiddenNodes((previous) => {
      const next = new Set(previous);
      for (const id of actionNodeIds) next.add(id);
      return next;
    });
    updateGroupSelection([]);
    if (selectedNodeId && actionNodeIds.includes(selectedNodeId)) {
      setSelectedNodeId(null);
      clearSelection();
    }
  }, [
    actionNodeIds,
    clearSelection,
    recordGraphChange,
    selectedNodeId,
    setHiddenNodes,
    setSelectedNodeId,
    updateGroupSelection,
  ]);

  const handleIsolateGroup = useCallback(() => {
    if (actionNodeIds.length === 0) return;
    recordGraphChange();
    setHiddenNodes(hiddenNodeIdsExcept(actionNodeSet));
  }, [
    actionNodeIds.length,
    actionNodeSet,
    hiddenNodeIdsExcept,
    recordGraphChange,
    setHiddenNodes,
  ]);

  const handleExpandGroup = useCallback(() => {
    if (actionNodeIds.length === 0) return;
    const expanded = new Set(actionNodeIds);
    for (const id of actionNodeIds) {
      for (const neighbor of getNeighbors(id)) expanded.add(neighbor);
    }
    updateGroupSelection([...expanded]);
  }, [actionNodeIds, getNeighbors, updateGroupSelection]);

  return {
    handleGroupSelectionChange,
    runCanvasGroupAction,
    handleHideGroup,
    handleIsolateGroup,
    handleExpandGroup,
  };
}
