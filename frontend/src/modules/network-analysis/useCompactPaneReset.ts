import { useCallback } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import { serializePropertyFilterParams } from "@/lib/propertyFilterParams";
import type {
  ContextMenuState,
  FocusTunnelMode,
  GraphUiSnapshot,
} from "./compact-ontology-pane-types";
import type {
  NetworkCanvasGroupAction,
  NetworkFilters,
  ShapeMode,
} from "./types";
import { DEFAULT_FILTERS, type NetworkData } from "./useNetworkData";

interface UseCompactPaneResetParams {
  filters: NetworkFilters;
  clearSelection: NetworkData["clearSelection"];
  setSelectedNodeId: Dispatch<SetStateAction<string | null>>;
  setContextMenu: Dispatch<SetStateAction<ContextMenuState | null>>;
  setLocatorSelectionKey: Dispatch<SetStateAction<string | null>>;
  setHiddenNodes: Dispatch<SetStateAction<Set<string>>>;
  setFocusTunnelMode: Dispatch<SetStateAction<FocusTunnelMode>>;
  setGraphUndoHistory: Dispatch<SetStateAction<GraphUiSnapshot[]>>;
  setGraphRedoHistory: Dispatch<SetStateAction<GraphUiSnapshot[]>>;
  setSelectedGroupNodeIds: Dispatch<SetStateAction<string[]>>;
  setLassoMode: Dispatch<SetStateAction<boolean>>;
  setPathSource: Dispatch<SetStateAction<{ id: string; label: string } | null>>;
  canvasPositionByIdRef: MutableRefObject<Map<string, [number, number]>>;
  setCanvasLayoutDirty: Dispatch<SetStateAction<boolean>>;
  setCanvasGroupAction: Dispatch<
    SetStateAction<NetworkCanvasGroupAction | null>
  >;
  nextCanvasActionId: () => number;
  clearPath: NetworkData["clearPath"];
  clearNodeHighlights: NetworkData["clearNodeHighlights"];
  setPathOnlyView: NetworkData["setPathOnlyView"];
  setShapeMode: Dispatch<SetStateAction<ShapeMode>>;
  refitGraph: NetworkData["refitGraph"];
  loadGraph: NetworkData["loadGraph"];
}

export function useCompactPaneReset(params: UseCompactPaneResetParams) {
  const {
    filters,
    clearSelection,
    setSelectedNodeId,
    setContextMenu,
    setLocatorSelectionKey,
    setHiddenNodes,
    setFocusTunnelMode,
    setGraphUndoHistory,
    setGraphRedoHistory,
    setSelectedGroupNodeIds,
    setLassoMode,
    setPathSource,
    canvasPositionByIdRef,
    setCanvasLayoutDirty,
    setCanvasGroupAction,
    nextCanvasActionId,
    clearPath,
    clearNodeHighlights,
    setPathOnlyView,
    setShapeMode,
    refitGraph,
    loadGraph,
  } = params;

  const handleFullReset = useCallback(() => {
    const alreadyOnDefaultGraph =
      filters.entity_types.length === 0 &&
      filters.relationship_types.length === 0 &&
      serializePropertyFilterParams(filters.property_filters).length === 0 &&
      filters.min_mention_count === DEFAULT_FILTERS.min_mention_count &&
      filters.max_nodes === DEFAULT_FILTERS.max_nodes &&
      filters.center_entity_ids.length === 0 &&
      filters.hops === DEFAULT_FILTERS.hops;
    clearSelection();
    setSelectedNodeId(null);
    setContextMenu(null);
    setLocatorSelectionKey(null);
    setHiddenNodes(new Set());
    setFocusTunnelMode("off");
    setGraphUndoHistory([]);
    setGraphRedoHistory([]);
    setSelectedGroupNodeIds([]);
    setLassoMode(false);
    setPathSource(null);
    canvasPositionByIdRef.current.clear();
    setCanvasLayoutDirty(false);
    setCanvasGroupAction({
      id: nextCanvasActionId(),
      type: "reset_positions",
      nodeIds: [],
    });
    clearPath();
    clearNodeHighlights();
    setPathOnlyView(false);
    setShapeMode("none");
    if (alreadyOnDefaultGraph) {
      refitGraph();
    } else {
      void loadGraph(DEFAULT_FILTERS, { force: true });
    }
  }, [
    canvasPositionByIdRef,
    clearNodeHighlights,
    clearPath,
    clearSelection,
    filters,
    loadGraph,
    nextCanvasActionId,
    refitGraph,
    setCanvasGroupAction,
    setCanvasLayoutDirty,
    setContextMenu,
    setFocusTunnelMode,
    setGraphRedoHistory,
    setGraphUndoHistory,
    setHiddenNodes,
    setLassoMode,
    setLocatorSelectionKey,
    setPathOnlyView,
    setPathSource,
    setSelectedGroupNodeIds,
    setSelectedNodeId,
    setShapeMode,
  ]);

  return { handleFullReset };
}
