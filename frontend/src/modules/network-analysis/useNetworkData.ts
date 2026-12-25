import { useNetworkPreparationReset } from "./useNetworkPreparationReset";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  BinaryCoordinateSpace,
  PackedNetworkBinaryGraph,
} from "./network-binary-format";
import { DEFAULT_NETWORK_NODE_WINDOW } from "./network-window";
import {
  COLOR_SELECTION_ENTITY_TYPE,
  DEFAULT_SIZE_METRIC,
  colorModeOf,
  colorPropertyKey,
  colorSelectionsEqual,
  type ColorMode,
  type ColorSelection,
  type GraphEdge,
  type GraphMeta,
  type GraphNode,
  type GraphResponse,
  type NetworkFilters,
  type PathInfo,
  type ShapeMode,
  type SizeMetric,
} from "./types";
import {
  prepareCompactLocalGraph,
  shouldUseCompactLocalLayout,
} from "./compactLocalGraph";
import { clampNetworkFilters } from "./networkGraphParams";
import { useGraphSelection } from "./useGraphSelection";
import { useGraphPathHighlights } from "./useGraphPathHighlights";
import { useGraphLoader } from "./useGraphLoader";
import { useGraphVisualProps } from "./useGraphVisualProps";
import { useGraphViewport } from "./useGraphViewport";

export const DEFAULT_FILTERS: NetworkFilters = {
  entity_types: [],
  relationship_types: [],
  min_mention_count: 1,
  max_nodes: DEFAULT_NETWORK_NODE_WINDOW,
  center_entity_ids: [],
  hops: 1,
  property_filters: {},
};

export interface UseNetworkDataOptions {
  /** Coordinate space this pane reads. ``lnglat`` swaps the browse window for
   *  the geographic viewport window and disables the full-projection load;
   *  everything else (filters, selection, search, paths) is unchanged, because
   *  geography is a second coordinate space on the same projection rather than
   *  a second graph. */
  space?: BinaryCoordinateSpace;
  /** Node sizing restored from saved pane state or an app embed's
   *  ``nodeSize``. Read once, on first render; later changes go through
   *  ``updateSizeMetric``. Absent means ``uniform``. */
  initialSizeMetric?: SizeMetric;
  entityTypeColors?: ReadonlyMap<string, string>;
}

export function useNetworkData(
  projectId: string | null,
  initialFilters?: Partial<NetworkFilters>,
  options?: UseNetworkDataOptions,
) {
  const space: BinaryCoordinateSpace = options?.space ?? "projection";
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [edges, setEdges] = useState<GraphEdge[]>([]);
  const nodesRef = useRef<GraphNode[]>([]);
  const edgesRef = useRef<GraphEdge[]>([]);
  const [binaryGraph, setBinaryGraph] =
    useState<PackedNetworkBinaryGraph | null>(null);
  const binaryGraphRef = useRef<PackedNetworkBinaryGraph | null>(null);
  const [meta, setMeta] = useState<GraphMeta | null>(null);
  const [filterMeta, setFilterMeta] = useState<GraphMeta | null>(null);
  const [filters, setFilters] = useState<NetworkFilters>(() =>
    clampNetworkFilters({ ...DEFAULT_FILTERS, ...initialFilters }),
  );
  const [highlightedPath, setHighlightedPath] = useState<string[]>([]);
  const [pathInfo, setPathInfo] = useState<PathInfo | null>(null);
  const [pathGraph, setPathGraph] = useState<GraphResponse | null>(null);
  const [pathOnly, setPathOnly] = useState(false);
  const [sizeMetric, setSizeMetric] = useState<SizeMetric>(
    () => options?.initialSizeMetric ?? DEFAULT_SIZE_METRIC,
  );
  // What the pane colours by. ``colorMode`` is derived rather than stored: a
  // property selection has no two-way form, and keeping both as state is how
  // they drift apart.
  const [colorSelection, setColorSelection] = useState<ColorSelection>(
    COLOR_SELECTION_ENTITY_TYPE,
  );
  const colorMode: ColorMode = colorModeOf(colorSelection);
  const colorProperty = colorPropertyKey(colorSelection);
  const [shapeMode, setShapeMode] = useState<ShapeMode>("none");
  const [loading, setLoading] = useState(false);
  const [loadingFullProjection, setLoadingFullProjection] = useState(false);
  const [projectionPreparing, setProjectionPreparing] = useState(false);
  // True while a geographic window for a different viewport is in flight.
  // The pane keeps the previous window drawn, so this is what stops its
  // counts being read as a statement about the current camera.
  const [geoWindowPending, setGeoWindowPending] = useState(false);
  const [projectionRecomputing, setProjectionRecomputing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Bumped on every real reload so the GPU canvas auto-fits then, but NOT on
  // viewport streaming (loadViewport) -- panning/zooming must not recenter.
  const [fitToken, setFitToken] = useState(0);

  // Latest-wins guard for loadGraph. The pane can trigger two
  // concurrent fetches during mount (the default ``loadGraph()`` in
  // the mount useEffect races an agent-applied filter patch from a
  // pending command), and whichever arrived last would overwrite
  // whichever arrived first — flashing the wrong graph briefly.
  const loadGenRef = useRef(0);
  const projectIdRef = useRef(projectId);
  // Retry and viewport callbacks read the latest project and filters.
  projectIdRef.current = projectId;
  const filtersRef = useRef(filters);
  filtersRef.current = filters;
  const nodeCountRef = useRef(0);
  useEffect(() => {
    nodeCountRef.current = nodes.length;
    nodesRef.current = nodes;
  }, [nodes]);
  useEffect(() => {
    edgesRef.current = edges;
  }, [edges]);

  const { applyVisualProps, typeColorMap } = useGraphVisualProps(options?.entityTypeColors);
  const latestVisualOptions = useRef({ sizeMetric, colorMode });
  latestVisualOptions.current = { sizeMetric, colorMode };
  useEffect(() => {
    if (!options?.entityTypeColors) return;
    const { sizeMetric: currentSize, colorMode: currentMode } = latestVisualOptions.current;
    setNodes((previous) =>
      previous.length ? applyVisualProps(previous, currentSize, currentMode) : previous,
    );
  }, [options?.entityTypeColors, applyVisualProps]);

  const { loadViewport, clearViewportTileCache } = useGraphViewport({
    projectId,
    filters,
    sizeMetric,
    colorMode,
    binaryGraphRef,
    projectIdRef,
    filtersRef,
    nodesRef,
    edgesRef,
    applyVisualProps,
    setNodes,
    setEdges,
    setMeta,
    setFilterMeta,
    setError,
  });

  const {
    loadGraph,
    loadFullProjection,
    loadGeoWindow,
    recomputeProjection,
    retryGeoArtifactBuild,
  } = useGraphLoader(
    {
      projectId,
      space,
      filters,
      sizeMetric,
      colorMode,
      colorProperty,
      binaryGraphRef,
      nodeCountRef,
      loadGenRef,
      projectIdRef,
      filtersRef,
      applyVisualProps,
      clearViewportTileCache,
      setFilters,
      setNodes,
      setEdges,
      setBinaryGraph,
      setMeta,
      setFilterMeta,
      setHighlightedPath,
      setPathInfo,
      setPathGraph,
      setPathOnly,
      setLoading,
      setLoadingFullProjection,
      setProjectionPreparing,
      setGeoWindowPending,
      setProjectionRecomputing,
      setError,
      setFitToken,
    },
  );

  const selection = useGraphSelection({
    projectId,
    nodesRef,
    edgesRef,
    binaryGraphRef,
    setError,
    setHighlightedPath,
    loadGraph,
  });

  const pathHighlights = useGraphPathHighlights({
    projectId,
    layer: filters.layer,
    loadGenRef,
    binaryGraphRef,
    nodes,
    edges,
    pathGraph,
    setError,
    setBinaryGraph,
    setNodes,
    setEdges,
    setMeta,
    setFitToken,
    setHighlightedPath,
    setPathInfo,
    setPathGraph,
    setPathOnly,
    applyVisualProps,
    sizeMetric,
    colorMode,
  });

  const clearAdmissionState = selection.clearAdmissionState;
  const resetPreparing = useCallback((signal?: AbortSignal | null) => {
    setNodes([]);
    setEdges([]);
    setBinaryGraph(null);
    setMeta(null);
    setFilterMeta(null);
    setHighlightedPath([]);
    setPathInfo(null);
    setPathGraph(null);
    setPathOnly(false);
    nodesRef.current = [];
    edgesRef.current = [];
    binaryGraphRef.current = null;
    clearViewportTileCache(signal);
    clearAdmissionState();
  }, [clearAdmissionState, clearViewportTileCache]);
  useNetworkPreparationReset(projectId, resetPreparing);

  const refitGraph = useCallback(() => {
    setFitToken((t) => t + 1);
  }, []);

  const updateSizeMetric = useCallback(
    (metric: SizeMetric) => {
      // No-op when unchanged — snapshot replay calls this on every
      // round-trip with the current value, and rebuilding the nodes
      // array via ``applyVisualProps`` would reseed the simulation
      // with fresh objects whose positions haven't been integrated.
      if (metric === sizeMetric) return;
      setSizeMetric(metric);
      setNodes((prev) => applyVisualProps(prev, metric, colorMode));
    },
    [sizeMetric, colorMode, applyVisualProps],
  );

  const updateColorSelection = useCallback(
    (next: ColorSelection) => {
      // Same no-op guard as the size metric: snapshot replay calls this with
      // the current value on every round-trip, and rebuilding the node array
      // would reseed the simulation with un-integrated positions.
      if (colorSelectionsEqual(next, colorSelection)) return;
      setColorSelection(next);
      setNodes((prev) => applyVisualProps(prev, sizeMetric, colorModeOf(next)));
    },
    [colorSelection, sizeMetric, applyVisualProps],
  );

  // The two-way form, kept for the agent command handle and the snapshot
  // replay, both of which speak in colour MODES.
  const updateColorMode = useCallback(
    (mode: ColorMode) => {
      updateColorSelection({ kind: mode });
    },
    [updateColorSelection],
  );

  const baseDisplayNodes = useMemo(
    () =>
      pathOnly && pathGraph
        ? applyVisualProps(pathGraph.nodes, sizeMetric, colorMode, options?.entityTypeColors)
        : nodes,
    [pathOnly, pathGraph, sizeMetric, colorMode, applyVisualProps, nodes, options?.entityTypeColors],
  );
  const baseDisplayEdges = pathOnly && pathGraph ? pathGraph.edges : edges;
  const displayMeta = pathOnly && pathGraph ? pathGraph.meta : meta;
  const displayBinaryGraph = pathOnly && pathGraph ? null : binaryGraph;
  const compactLocalLayout = shouldUseCompactLocalLayout(
    displayBinaryGraph !== null,
    baseDisplayNodes.length,
  );
  const displayGraph = useMemo(
    () =>
      compactLocalLayout
        ? prepareCompactLocalGraph(baseDisplayNodes, baseDisplayEdges)
        : { nodes: baseDisplayNodes, edges: baseDisplayEdges },
    [baseDisplayEdges, baseDisplayNodes, compactLocalLayout],
  );

  return {
    nodes: displayGraph.nodes,
    edges: displayGraph.edges,
    binaryGraph: displayBinaryGraph,
    meta: displayMeta,
    filterMeta,
    filters,
    selectedNode: selection.selectedNode,
    selectedNodeLoading: selection.selectedNodeLoading,
    searchResults: selection.searchResults,
    highlightedPath,
    highlightedNodeIds: pathHighlights.highlightedNodeIds,
    pathInfo,
    pathOnly,
    canShowPathOnly: pathGraph !== null,
    sizeMetric,
    colorMode,
    colorSelection,
    shapeMode,
    loading,
    loadingFullProjection,
    projectionPreparing,
    geoWindowPending,
    projectionRecomputing,
    error,
    fitToken,
    loadGraph,
    loadFullProjection,
    loadViewport,
    loadGeoWindow,
    selectNode: selection.selectNode,
    clearSelection: selection.clearSelection,
    exploreAround: selection.exploreAround,
    searchEntities: selection.searchEntities,
    findPath: pathHighlights.findPath,
    highlightPath: pathHighlights.highlightPath,
    highlightNodes: pathHighlights.highlightNodes,
    includeSubgraph: pathHighlights.includeSubgraph,
    clearPath: pathHighlights.clearPath,
    clearNodeHighlights: pathHighlights.clearNodeHighlights,
    refitGraph,
    setPathOnlyView: pathHighlights.setPathOnlyView,
    recomputeProjection,
    retryGeoArtifactBuild,
    updateSizeMetric,
    updateColorMode,
    updateColorSelection,
    updateShapeMode: setShapeMode,
    typeColorMap: typeColorMap.current,
  };
}

export type NetworkData = ReturnType<typeof useNetworkData>;
