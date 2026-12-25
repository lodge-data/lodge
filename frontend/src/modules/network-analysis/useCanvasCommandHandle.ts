import { useEffect, useRef } from "react";
import type { Dispatch, SetStateAction } from "react";
import {
  parseHighlightNodes,
  parseHighlightPath,
  parseIncludeSubgraph,
} from "./graphCommandParsers";
import {
  buildFilterPatch,
  FILTER_COMMAND_FIELDS,
  validateId,
  type NetworkPaneHandle,
  type NetworkPaneHandleRef,
} from "./paneHandle";
import {
  NODE_SIZE_VALUES,
  nodeSizeFromSizeMetric,
  sizeMetricFromCommand,
} from "./nodeSize";
import type { GraphEdge, GraphNode, NetworkFilters, ShapeMode } from "./types";
import type { NetworkData } from "./useNetworkData";
import { defineText, useI18n } from "@/lib/i18n";

/** Fields ``applyCommand`` acts on beyond the filter half. Exported so the
 *  drift test can check this list against the code that reads these fields. */
export const HANDLE_COMMAND_FIELDS: readonly string[] = [
  "reset",
  "geo_temporal",
  "node_size",
  // Legacy spelling of node_size, still honoured on live commands.
  "size_metric",
  "color_mode",
  "color_property",
  "shape_mode",
  "path_only",
  "clear_path",
  "clear_highlights",
  "clear_selection",
  "select_entity_id",
  "focus_entity_id",
  "highlight_nodes",
  "highlight_path",
  "include_subgraph",
  "find_path_from",
  "find_path_to",
  "search_query",
  "hide_node_id",
  "clear_hidden",
  "recompute_projection",
  "refresh_live",
  // Consumed by the embed layer before the pane sees the command; listed so
  // a command carrying only those is not reported as acting on nothing.
  "view_mode",
  "pane_index",
  "show_filters_panel",
];

const GEO_COMMAND_PREFIX = "geo_";

/** The fields a command named that this pane acts on nothing for, or null
 *  when it named at least one. Formatted for a message, so an empty command
 *  reads as "nothing at all" rather than an empty list. */
export function commandFieldsNotActedOn(cmd: Record<string, unknown>): string | null {
  const known = new Set([...FILTER_COMMAND_FIELDS, ...HANDLE_COMMAND_FIELDS]);
  const names = Object.keys(cmd);
  if (
    names.some((name) => known.has(name) || name.startsWith(GEO_COMMAND_PREFIX))
  ) {
    return null;
  }
  return names.length > 0 ? names.join(", ") : "nothing at all";
}

interface UseCanvasCommandHandleParams {
  handleRef?: NetworkPaneHandleRef;
  loading: boolean;
  error: string | null;
  nodes: GraphNode[];
  edges: GraphEdge[];
  graphNodeCount: number;
  graphEdgeCount: number;
  meta: NetworkData["meta"];
  filters: NetworkFilters;
  sizeMetric: NetworkData["sizeMetric"];
  colorMode: NetworkData["colorMode"];
  shapeMode: ShapeMode;
  pathSource: { id: string; label: string } | null;
  pathOnly: boolean;
  canShowPathOnly: boolean;
  projectionRecomputing: boolean;
  selectedNodeId: string | null;
  highlightedPath: string[];
  highlightedNodeIds: string[];
  hiddenNodes: Set<string>;
  getGeoTemporalSelection: () => Record<string, number>;
  restoreGeoTemporalSelection: (value: unknown) => boolean;
  refreshLive: () => boolean;
  searchResults: NetworkData["searchResults"];
  handleFullReset: () => void;
  loadGraph: NetworkData["loadGraph"];
  selectNode: NetworkData["selectNode"];
  updateSizeMetric: NetworkData["updateSizeMetric"];
  updateColorMode: NetworkData["updateColorMode"];
  updateColorSelection: NetworkData["updateColorSelection"];
  colorPropertyKeys: readonly string[];
  setShapeMode: Dispatch<SetStateAction<ShapeMode>>;
  setPathOnlyView: NetworkData["setPathOnlyView"];
  clearPath: NetworkData["clearPath"];
  clearNodeHighlights: NetworkData["clearNodeHighlights"];
  highlightPath: NetworkData["highlightPath"];
  includeSubgraph: NetworkData["includeSubgraph"];
  highlightNodes: NetworkData["highlightNodes"];
  refitGraph: NetworkData["refitGraph"];
  recomputeProjection: NetworkData["recomputeProjection"];
  clearSelection: NetworkData["clearSelection"];
  setSelectedNodeId: Dispatch<SetStateAction<string | null>>;
  selectOrLoadNode: (nodeId: string, focusMode: "if-missing" | "never") => void;
  /** Select an entity and move the map to where and when it is. */
  focusEntityOnMap: (entityId: string) => void;
  findPath: NetworkData["findPath"];
  searchEntities: NetworkData["searchEntities"];
  setHiddenNodes: Dispatch<SetStateAction<Set<string>>>;
  persistedGeoState: Record<string, unknown>;
  restorePersistedGeoState: (command: Record<string, unknown>) => void;
}

export function useCanvasCommandHandle(params: UseCanvasCommandHandleParams) {
  const { t: i18nT } = useI18n();
  const {
    handleRef,
    loading,
    error,
    nodes,
    edges,
    graphNodeCount,
    graphEdgeCount,
    meta,
    filters,
    sizeMetric,
    colorMode,
    shapeMode,
    pathSource,
    pathOnly,
    canShowPathOnly,
    projectionRecomputing,
    selectedNodeId,
    highlightedPath,
    highlightedNodeIds,
    hiddenNodes,
    getGeoTemporalSelection,
    restoreGeoTemporalSelection,
    refreshLive,
    searchResults,
    handleFullReset,
    loadGraph,
    selectNode,
    updateSizeMetric,
    updateColorMode,
    updateColorSelection,
    colorPropertyKeys,
    setShapeMode,
    setPathOnlyView,
    clearPath,
    clearNodeHighlights,
    highlightPath,
    includeSubgraph,
    highlightNodes,
    refitGraph,
    recomputeProjection,
    clearSelection,
    setSelectedNodeId,
    selectOrLoadNode,
    focusEntityOnMap,
    findPath,
    searchEntities,
    setHiddenNodes,
    persistedGeoState,
    restorePersistedGeoState,
  } = params;

  // The geographic settings are read through a ref rather than captured:
  // the workspace polls ``getState`` every half second to persist what
  // changed, and a value captured when the handle was last published is
  // exactly what that poll must not see. Toggling an overlay, a label
  // style, or a region key changed nothing else the handle depends on, so
  // the poll kept reading the old settings and the change never persisted.
  const persistedGeoStateRef = useRef(persistedGeoState);
  persistedGeoStateRef.current = persistedGeoState;

  // Imperative handle exposed to the parent. ``handleRef`` is a
  // callback ref — we publish on every render where the exposed
  // state/closures changed, and null it on unmount so a stale
  // reference can't dispatch against a torn-down hook instance.
  useEffect(() => {
    if (!handleRef) return;
    const handle: NetworkPaneHandle = {
      getState: () => ({
        kind: "ontology",
        loading,
        error,
        node_count: graphNodeCount,
        edge_count: graphEdgeCount,
        total_entities: meta?.total_entities ?? null,
        filters,
        node_size: nodeSizeFromSizeMetric(sizeMetric),
        color_mode: colorMode,
        shape_mode: shapeMode,
        path_from_id: pathSource?.id ?? null,
        path_only: pathOnly,
        can_show_path_only: canShowPathOnly,
        projection_recomputing: projectionRecomputing,
        selected_node_id: selectedNodeId,
        highlighted_path: highlightedPath,
        highlighted_node_ids: highlightedNodeIds,
        hidden_node_count: hiddenNodes.size,
        geo_temporal: getGeoTemporalSelection(),
        ...persistedGeoStateRef.current,
        search_results: searchResults.map((r) => ({
          id: r.id,
          label: r.canonical_name,
          entity_type: r.entity_type,
        })),
      }),
      applyCommand: async (cmd) => {
        const unknown = commandFieldsNotActedOn(cmd);
        if (unknown !== null) {
          // Reported rather than ignored: the caller is an agent or an app,
          // neither of which can see that the pane did nothing.
          return {
            ok: false,
            message: i18nT(
              "This pane acts on no field of that command; it named {fields}",
              { fields: unknown },
            ),
          };
        }
        // Validated before anything applies, so a bad value leaves the pane
        // exactly as it was instead of half-applying the command.
        const requestedSize = sizeMetricFromCommand(cmd);
        if (requestedSize === "invalid") {
          return {
            ok: false,
            message: i18nT("node_size must be one of {values}", {
              values: NODE_SIZE_VALUES.join(", "),
            }),
          };
        }
        restorePersistedGeoState(cmd);
        if (
          "geo_temporal" in cmd &&
          !restoreGeoTemporalSelection(cmd.geo_temporal)
        ) {
          return {
            ok: false,
            message: i18nT("Invalid geographic replay window"),
          };
        }
        if (cmd.reset) {
          handleFullReset();
          return { ok: true, message: i18nT("Reset network pane") };
        }

        let filterPatch: ReturnType<typeof buildFilterPatch>;
        try {
          filterPatch = buildFilterPatch(cmd);
        } catch (error) {
          return {
            ok: false,
            message: error instanceof Error ? error.message : String(error),
          };
        }
        if (filterPatch) loadGraph(filterPatch);

        if (requestedSize !== null) updateSizeMetric(requestedSize);
        if (cmd.color_mode === "object_state") {
          updateColorSelection({ kind: "object_state" });
        } else if (
          cmd.color_mode === "entity_type" ||
          cmd.color_mode === "community"
        ) {
          updateColorMode(cmd.color_mode);
        }
        if ("color_property" in cmd) {
          const key = cmd.color_property;
          if (key === null) {
            updateColorSelection({ kind: "entity_type" });
          } else if (typeof key === "string" && key !== "") {
            if (
              colorPropertyKeys.length > 0 &&
              !colorPropertyKeys.includes(key)
            ) {
              return {
                ok: false,
                message: defineText(
                  "Unknown color property '{key}'. Offered: {properties}",
                  {
                    key,
                    properties: colorPropertyKeys.slice(0, 40).join(", "),
                  },
                ),
              };
            }
            updateColorSelection({ kind: "property", key });
          } else {
            return {
              ok: false,
              message: i18nT("color_property must be a property name or null"),
            };
          }
        }
        if (cmd.shape_mode === "none" || cmd.shape_mode === "entity_type") {
          setShapeMode(cmd.shape_mode);
        }
        if (typeof cmd.path_only === "boolean" && !("highlight_path" in cmd)) {
          setPathOnlyView(cmd.path_only);
        }
        if (cmd.clear_path) {
          clearPath();
        }
        if (cmd.clear_highlights) {
          clearNodeHighlights();
        }
        if ("highlight_path" in cmd) {
          const path = parseHighlightPath(cmd.highlight_path);
          if (!path) {
            return {
              ok: false,
              message: i18nT(
                "highlight_path must include entity_ids with at least two ids",
              ),
            };
          }
          return highlightPath(path, cmd.path_only === true);
        }
        if ("include_subgraph" in cmd) {
          const subgraph = parseIncludeSubgraph(cmd.include_subgraph);
          if (!subgraph) {
            return {
              ok: false,
              message: i18nT("include_subgraph must include valid nodes"),
            };
          }
          return includeSubgraph(subgraph);
        }
        if ("highlight_nodes" in cmd) {
          const nodesToHighlight = parseHighlightNodes(cmd.highlight_nodes);
          if (!nodesToHighlight) {
            return {
              ok: false,
              message: i18nT("highlight_nodes must include entity_ids"),
            };
          }
          return highlightNodes(nodesToHighlight);
        }
        if (cmd.recompute_projection) {
          void recomputeProjection();
        }
        if (cmd.refresh_live) {
          refreshLive();
        }

        // Every entity-id field flows into an API path segment
        // (``/network/entity/{id}``, ``/network/shortest-path?from=...``),
        // so gate on UUID_RE before dispatching. Matches the contract
        // the snapshot codec already applies.
        if (cmd.clear_selection) {
          clearSelection();
          setSelectedNodeId(null);
        }
        const selectId = validateId(cmd.select_entity_id);
        if (selectId) {
          selectOrLoadNode(selectId, "never");
        }
        // Selecting highlights; focusing also GOES there. An app listing rows
        // beside the map wants the second one, because a highlight on a mark
        // that is off screen, or outside the playhead, looks exactly like the
        // click did nothing.
        const focusId = validateId(cmd.focus_entity_id);
        if (focusId) {
          selectOrLoadNode(focusId, "if-missing");
          focusEntityOnMap(focusId);
        }
        const pathFrom = validateId(cmd.find_path_from);
        const pathTo = validateId(cmd.find_path_to);
        if (pathFrom && pathTo) {
          return await findPath(pathFrom, pathTo);
        }
        if ("find_path_from" in cmd || "find_path_to" in cmd) {
          return {
            ok: false,
            message: i18nT(
              "Path commands require valid source and target entity ids",
            ),
          };
        }

        if (typeof cmd.search_query === "string") {
          searchEntities(cmd.search_query);
        }

        const hideId = validateId(cmd.hide_node_id);
        if (hideId) {
          setHiddenNodes((prev) => {
            if (prev.has(hideId)) return prev;
            const next = new Set(prev);
            next.add(hideId);
            return next;
          });
        }
        if (cmd.clear_hidden) {
          setHiddenNodes(new Set());
        }
        return { ok: true };
      },
    };
    handleRef(handle);
    return () => {
      handleRef(null);
    };
    // handleRef shouldn't be in the dep list — parents pass a fresh
    // callback ref each render by design (it's a slot assigner), and
    // the handle body is the same as long as the hook values are.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    loading,
    error,
    nodes,
    edges,
    meta,
    filters,
    sizeMetric,
    colorMode,
    shapeMode,
    pathOnly,
    canShowPathOnly,
    projectionRecomputing,
    pathSource,
    selectedNodeId,
    highlightedPath,
    highlightedNodeIds,
    hiddenNodes,
    getGeoTemporalSelection,
    restoreGeoTemporalSelection,
    searchResults,
    loadGraph,
    selectNode,
    clearSelection,
    searchEntities,
    findPath,
    highlightNodes,
    includeSubgraph,
    clearPath,
    clearNodeHighlights,
    refitGraph,
    setPathOnlyView,
    recomputeProjection,
    updateSizeMetric,
    updateColorMode,
    selectOrLoadNode,
    focusEntityOnMap,
    handleFullReset,
  ]);
}
