import { useCallback, useEffect, useRef } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import type {
  ColorMode,
  GraphEdge,
  GraphMeta,
  GraphNode,
  GraphResponse,
  NetworkFilters,
  SizeMetric,
} from "./types";
import {
  binaryGraphSatisfiesViewportWindow,
  canUseBinaryBrowseWindow,
  fetchGraphResponse,
  filtersEqual,
} from "./networkGraphParams";
import {
  mergeFilterMeta,
  mergeGraphEdges,
  mergeGraphNodes,
  mergeViewportMeta,
} from "./networkGraphMerge";
import {
  quantizeViewportTile,
  viewportTileKey,
} from "./networkViewportTiles";
import { defineSourceText } from "@/lib/i18n";
import {
  type ViewportBounds,
  type ViewportTileStore,
  applyViewportTileResponse,
  createViewportTileStore,
  recordViewportTileRequest,
} from "@lodge-labs/gpu-graph";

interface UseGraphViewportParams {
  projectId: string | null;
  filters: NetworkFilters;
  sizeMetric: SizeMetric;
  colorMode: ColorMode;
  binaryGraphRef: MutableRefObject<PackedNetworkBinaryGraph | null>;
  projectIdRef: MutableRefObject<string | null>;
  filtersRef: MutableRefObject<NetworkFilters>;
  nodesRef: MutableRefObject<GraphNode[]>;
  edgesRef: MutableRefObject<GraphEdge[]>;
  applyVisualProps: (
    nodes: GraphNode[],
    metric: SizeMetric,
    mode: ColorMode,
  ) => GraphNode[];
  setNodes: Dispatch<SetStateAction<GraphNode[]>>;
  setEdges: Dispatch<SetStateAction<GraphEdge[]>>;
  setMeta: Dispatch<SetStateAction<GraphMeta | null>>;
  setFilterMeta: Dispatch<SetStateAction<GraphMeta | null>>;
  setError: Dispatch<SetStateAction<string | null>>;
}

export function useGraphViewport(params: UseGraphViewportParams) {
  const {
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
  } = params;

  const pendingViewportTileKeysRef = useRef<Set<string>>(new Set());
  const viewportRequestRef = useRef<AbortController | null>(null);
  // Holds both the cached tiles and the last tile REQUESTED, because trimming
  // needs the second to decide what to drop from the first. See
  // ``networkViewportTiles`` for why request order and response order differ.
  const viewportTileStoreRef = useRef<ViewportTileStore<GraphResponse> | null>(
    null,
  );
  if (viewportTileStoreRef.current === null) {
    viewportTileStoreRef.current = createViewportTileStore<GraphResponse>();
  }
  // Read through the ref inside the callbacks rather than closing over the
  // value: the store is stable for the life of the hook, and a local would
  // become a dependency of every callback that touches it.
  const clearViewportTileCache = useCallback((preserveSignal?: AbortSignal | null) => {
    // The request that reported preparation must keep polling its own job.
    if (viewportRequestRef.current?.signal !== preserveSignal) {
      viewportRequestRef.current?.abort();
      viewportRequestRef.current = null;
    }
    pendingViewportTileKeysRef.current.clear();
    viewportTileStoreRef.current!.data.clear();
    // ``latestKey`` is deliberately NOT reset. A key that is not in ``data``
    // costs nothing -- eviction simply never matches it -- and clearing it
    // would put responses already in flight back on the plain oldest-first
    // policy for the window right after a clear, which is exactly when the
    // expensive wide tile is most likely to be outstanding. The next request
    // overwrites it anyway.
  }, []);

  useEffect(
    () => () => {
      viewportRequestRef.current?.abort();
    },
    [],
  );

  // Viewport-streamed window: fetch snapped edge tiles as the user pans/zooms
  // a graph too large to load whole. Deliberately does NOT toggle ``loading``
  // (would blank the canvas every pan) or bump ``fitToken`` (would recenter).
  // Completed tiles merge as a bounded hot cache. Only the newest request may
  // remain in flight; retaining overlapping SQL while the camera moves can
  // exhaust the API host long after the browser has abandoned those responses.
  const loadViewport = useCallback(
    async (bbox: ViewportBounds) => {
      if (!projectId) return;
      if (
        binaryGraphSatisfiesViewportWindow(binaryGraphRef.current, filters) &&
        canUseBinaryBrowseWindow(filters)
      ) {
        return;
      }
      const requestFilters = filters;
      const tile = quantizeViewportTile(bbox);
      const tileKey = viewportTileKey(projectId, requestFilters, tile);
      // Recorded before the early return, so a camera that comes to rest on a
      // tile already in the cache still marks it as the one to protect.
      recordViewportTileRequest(viewportTileStoreRef.current!, tileKey);
      if (
        pendingViewportTileKeysRef.current.has(tileKey) ||
        viewportTileStoreRef.current!.data.has(tileKey)
      ) {
        return;
      }
      viewportRequestRef.current?.abort();
      pendingViewportTileKeysRef.current.clear();
      const controller = new AbortController();
      viewportRequestRef.current = controller;
      pendingViewportTileKeysRef.current.add(tileKey);
      try {
        const data = await fetchGraphResponse(
          projectId,
          requestFilters,
          tile,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        if (
          projectIdRef.current !== projectId ||
          !filtersEqual(filtersRef.current, requestFilters)
        ) {
          return;
        }
        applyViewportTileResponse(viewportTileStoreRef.current!, tileKey, data);
        let mergedNodes: GraphNode[] = [];
        let mergedEdges: GraphEdge[] = [];
        for (const tileData of viewportTileStoreRef.current!.data.values()) {
          mergedNodes = mergeGraphNodes(
            mergedNodes,
            tileData.nodes,
            applyVisualProps,
            sizeMetric,
            colorMode,
          );
          mergedEdges = mergeGraphEdges(mergedEdges, tileData.edges);
        }
        nodesRef.current = mergedNodes;
        edgesRef.current = mergedEdges;
        setNodes(mergedNodes);
        setEdges(mergedEdges);
        setMeta((prev) =>
          mergeViewportMeta(
            prev,
            data.meta,
            binaryGraphRef.current?.nodeCount ?? mergedNodes.length,
            (binaryGraphRef.current?.edgeCount ?? 0) + mergedEdges.length,
          ),
        );
        setFilterMeta((prev) => mergeFilterMeta(prev, data.meta));
      } catch (err) {
        if (controller.signal.aborted) return;
        if (
          projectIdRef.current === projectId &&
          filtersEqual(filtersRef.current, requestFilters)
        ) {
          setError(
            err instanceof Error
              ? err.message
              : defineSourceText("Failed to load viewport"),
          );
        }
      } finally {
        pendingViewportTileKeysRef.current.delete(tileKey);
        if (viewportRequestRef.current === controller) {
          viewportRequestRef.current = null;
        }
      }
    },
    [
      projectId,
      filters,
      sizeMetric,
      colorMode,
      applyVisualProps,
      binaryGraphRef,
      projectIdRef,
      filtersRef,
      nodesRef,
      edgesRef,
      setNodes,
      setEdges,
      setMeta,
      setFilterMeta,
      setError,
    ],
  );

  return { loadViewport, clearViewportTileCache };
}
