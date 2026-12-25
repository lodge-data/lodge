import { useCallback, useEffect, useMemo, useRef } from "react";
import type { Dispatch, SetStateAction } from "react";
import type { NetworkRenderStats } from "./BinaryGpuNetworkCanvas";
import {
  boundsOfNodes,
  type NetworkCanvasRenderer,
} from "./network-gpu-scene";
import {
  FORCE_RENDER_MAX_NODES,
  GPU_RENDER_MAX_NODES,
  hiddenWindowCounts,
} from "./network-window";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import { hasNarrowingFilters } from "./networkGraphParams";
import type { GraphEdge, GraphNode, NetworkFilters, ShapeMode } from "./types";
import type { NetworkData } from "./useNetworkData";
import { shouldUseCompactLocalLayout } from "./compactLocalGraph";
import {
  projectionBusy as isProjectionBusy,
  projectionExecutionActive,
  projectionLabel as labelForProjection,
} from "./projectionBadge";
import { getActiveLocale } from "@/lib/i18n";
import {
  viewportBoundsSimilar,
  type ViewportChange,
} from "@lodge-labs/gpu-graph";

interface UseCompactGraphLoadingParams {
  projectId: string | null;
  binaryGraph?: PackedNetworkBinaryGraph | null;
  nodes: GraphNode[];
  edges: GraphEdge[];
  meta: NetworkData["meta"];
  filters: NetworkFilters;
  shapeMode: ShapeMode;
  pathOnly: boolean;
  loading: boolean;
  loadingFullProjection: boolean;
  projectionPreparing: boolean;
  projectionRecomputing: boolean;
  error: string | null;
  loadGraph: NetworkData["loadGraph"];
  loadFullProjection: NetworkData["loadFullProjection"];
  loadViewport: NetworkData["loadViewport"];
  renderStats: NetworkRenderStats | null;
  setRenderStats: Dispatch<SetStateAction<NetworkRenderStats | null>>;
}

export function useCompactGraphLoading(params: UseCompactGraphLoadingParams) {
  const {
    projectId,
    binaryGraph,
    nodes,
    edges,
    meta,
    filters,
    shapeMode,
    pathOnly,
    loading,
    loadingFullProjection,
    projectionPreparing,
    projectionRecomputing,
    error,
    loadGraph,
    loadFullProjection,
    loadViewport,
    renderStats,
    setRenderStats,
  } = params;
  const viewportLoadTimerRef = useRef<ReturnType<typeof setTimeout> | null>(
    null,
  );

  useEffect(() => {
    if (!projectId) return;
    void loadGraph();
    // loadGraph identity changes with visual mapping callbacks; this
    // startup fetch is scoped to project switches so metric/color changes don't
    // refetch a million-node artifact.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  const graphWindow = meta?.graph_window ?? null;
  const projection = meta?.graph_projection;
  // Use the GPU/WebGL renderer for fresh projections: it draws the precomputed
  // force layout at full scale (100K+ nodes) from typed arrays. Before the
  // first graph response, projection status is unknown; keep the GPU ceiling
  // so the all-nodes default is not prematurely shrunk to the force fallback.
  // Once the API proves the projection is stale/missing, cap to the force
  // renderer so a fallback render cannot lock the tab.
  const compactLocalLayout = shouldUseCompactLocalLayout(
    !!binaryGraph,
    nodes.length,
  );
  const gpuEligible =
    !compactLocalLayout &&
    shapeMode === "none" &&
    (projectionPreparing ||
      projectionExecutionActive(projection) ||
      !projection ||
      projection.status === "fresh" ||
      projection.status === "filtered");
  const gpuActive =
    !compactLocalLayout &&
    shapeMode === "none" &&
    projection?.status === "fresh";
  const renderer: NetworkCanvasRenderer | undefined = gpuActive
    ? "gpu"
    : compactLocalLayout
      ? "force"
      : undefined;
  const nodeWindowCeiling = gpuEligible
    ? GPU_RENDER_MAX_NODES
    : FORCE_RENDER_MAX_NODES;
  const totalGraphSize = meta?.total_entities ?? 0;
  const graphNodeCount = binaryGraph?.nodeCount ?? nodes.length;
  const graphEdgeCount = (binaryGraph?.edgeCount ?? 0) + edges.length;
  const fullProjectionLoaded =
    totalGraphSize > nodeWindowCeiling &&
    graphNodeCount >= totalGraphSize &&
    graphWindow?.has_more_nodes === false;

  useEffect(() => {
    if (
      !projectId ||
      loading ||
      loadingFullProjection ||
      projectionPreparing ||
      error ||
      graphNodeCount > 0
    ) {
      return;
    }
    void loadGraph();
  }, [
    error,
    graphNodeCount,
    loadGraph,
    loadFullProjection,
    loading,
    loadingFullProjection,
    projectionPreparing,
    projectId,
  ]);
  const defaultUnfilteredGraph = !hasNarrowingFilters(filters);
  useEffect(() => {
    if (
      !projectId ||
      binaryGraph ||
      !defaultUnfilteredGraph ||
      fullProjectionLoaded ||
      loadingFullProjection ||
      projectionPreparing ||
      error ||
      totalGraphSize <= nodeWindowCeiling
    ) {
      return;
    }
    void loadFullProjection();
  }, [
    binaryGraph,
    defaultUnfilteredGraph,
    error,
    fullProjectionLoaded,
    loadFullProjection,
    loadingFullProjection,
    nodeWindowCeiling,
    projectionPreparing,
    projectId,
    totalGraphSize,
  ]);

  // Safety: if the active renderer's ceiling drops below the current window
  // (projection went stale, or shape mode flipped us to the force renderer),
  // shrink the window and reload. Without this we could hand the in-browser
  // force simulation a 100K-node graph and lock the tab.
  useEffect(() => {
    if (filters.max_nodes > nodeWindowCeiling) {
      loadGraph({ max_nodes: nodeWindowCeiling });
    }
  }, [filters.max_nodes, nodeWindowCeiling, loadGraph]);

  // Viewport streaming: when GPU-rendering a graph larger than the loaded
  // node or edge window, panning/zooming reloads the visible bounds. Edge-only
  // streaming matters for full-node overviews that intentionally start with a
  // sparse global edge sample.
  const canStreamViewport =
    gpuActive &&
    !pathOnly &&
    filters.center_entity_ids.length === 0 &&
    (meta?.graph_window?.has_more_nodes === true ||
      meta?.graph_window?.has_more_edges === true);
  // Bounds of what's currently loaded. We only stream when the viewport has
  // moved/zoomed away from these bounds -- so the initial fitted overview (and
  // sub-pixel jitter) never triggers a redundant refetch, but zooming into a
  // sub-region or panning to a new area does. Robust regardless of whether the
  // programmatic fit emits a viewport change.
  const loadedBounds = useMemo(() => boundsOfNodes(nodes), [nodes]);
  const handleViewportChange = useCallback(
    ({ bounds, localDetail }: ViewportChange) => {
      if (!canStreamViewport) return;
      if (!localDetail) return;
      if (loadedBounds && viewportBoundsSimilar(bounds, loadedBounds)) return;
      if (viewportLoadTimerRef.current !== null) {
        clearTimeout(viewportLoadTimerRef.current);
      }
      viewportLoadTimerRef.current = setTimeout(() => {
        viewportLoadTimerRef.current = null;
        void loadViewport(bounds);
      }, 200);
    },
    [canStreamViewport, loadedBounds, loadViewport],
  );
  useEffect(
    () => () => {
      if (viewportLoadTimerRef.current !== null) {
        clearTimeout(viewportLoadTimerRef.current);
      }
    },
    [canStreamViewport, loadViewport],
  );
  const projectionBusy = isProjectionBusy(projection, projectionRecomputing);
  const projectionLabel = useMemo(
    () => labelForProjection(projection),
    [projection],
  );
  const projectionTone =
    projectionLabel === "Projection fresh"
      ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
      : projectionLabel === "Projection queued" ||
          projectionLabel === "Projection running"
        ? "border-sky-500/30 bg-sky-500/10 text-sky-700 dark:text-sky-300"
        : "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300";
  const hiddenCounts = hiddenWindowCounts(meta, graphNodeCount, graphEdgeCount);
  const windowStatusTitle = graphWindow
    ? [
        `${graphNodeCount.toLocaleString(getActiveLocale())} of ${meta?.total_entities.toLocaleString(getActiveLocale()) ?? graphNodeCount.toLocaleString(getActiveLocale())} nodes`,
        `${graphEdgeCount.toLocaleString(getActiveLocale())} of ${meta?.total_relationships.toLocaleString(getActiveLocale()) ?? graphEdgeCount.toLocaleString(getActiveLocale())} edges`,
        renderStats && renderStats.visibleNodes < renderStats.loadedNodes
          ? `${renderStats.visibleNodes.toLocaleString(getActiveLocale())} nodes visible after filters`
          : null,
        renderStats && renderStats.renderedEdges < renderStats.loadedEdges
          ? `${renderStats.renderedEdges.toLocaleString(getActiveLocale())} edges drawn at this zoom`
          : null,
        graphWindow.has_more_nodes || graphWindow.has_more_edges
          ? `${hiddenCounts.nodes.toLocaleString(getActiveLocale())} nodes and ${hiddenCounts.edges.toLocaleString(getActiveLocale())} edges outside this window`
          : null,
      ]
        .filter(Boolean)
        .join(" · ")
    : undefined;

  const handleRenderStatsChange = useCallback(
    (stats: NetworkRenderStats) => {
      setRenderStats((current) => {
        if (
          current &&
          current.loadedNodes === stats.loadedNodes &&
          current.visibleNodes === stats.visibleNodes &&
          current.loadedEdges === stats.loadedEdges &&
          current.renderedEdges === stats.renderedEdges &&
          current.hiddenNodesByFilter === stats.hiddenNodesByFilter &&
          current.hiddenEdgesByFilter === stats.hiddenEdgesByFilter &&
          current.hiddenEdgesByLod === stats.hiddenEdgesByLod
        ) {
          return current;
        }
        return stats;
      });
    },
    [setRenderStats],
  );

  return {
    graphWindow,
    projection,
    gpuActive,
    renderer,
    graphNodeCount,
    graphEdgeCount,
    fullProjectionLoaded,
    handleViewportChange,
    handleRenderStatsChange,
    projectionBusy,
    projectionLabel,
    projectionTone,
    hiddenCounts,
    windowStatusTitle,
  };
}
