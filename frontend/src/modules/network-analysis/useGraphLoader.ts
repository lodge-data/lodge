import { useCallback, useEffect, useMemo, useRef } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import { apiFetch, apiFetchCachedArrayBufferResult } from "@/api/client";
import {
  parseNetworkBinaryGraphPacked,
  type BinaryCoordinateSpace,
  type PackedNetworkBinaryGraph,
} from "./network-binary-format";
import {
  GEO_WORLD_BOUNDS,
  quantizeViewportTile,
  viewportTileKey,
} from "./networkViewportTiles";
import { geoWindowPendingFor } from "./geo/geoPlacementSummary";
import { useOverviewUpgrade } from "./overviewInteraction";
import type {
  ColorMode,
  GraphEdge,
  GraphMeta,
  GraphNode,
  GraphProjectionRecomputeResponse,
  GraphResponse,
  NetworkFilters,
  PathInfo,
  SizeMetric,
} from "./types";
import {
  binaryGraphSatisfiesWindow,
  buildBinaryGraphParams,
  buildBinaryOverviewGraphParams,
  buildGeoBinaryGraphParams,
  canUseBinaryBrowseWindow,
  clampNetworkFilters,
  fetchGraphResponse,
  filtersEqual,
  GEO_WORLD_VIEWPORT,
  isBinaryClientSidePatch,
  isWindowOnlyPatch,
  shouldUseOverviewFirstPaint,
} from "./networkGraphParams";
import { mergeFilterMeta } from "./networkGraphMerge";
import {
  applyBinaryProjectionHeaders,
  preparingProjectionMeta,
  projectionRetryDelayMs,
} from "./networkProjectionStatus";
import { defineSourceText } from "@/lib/i18n";
import {
  type ViewportBounds,
} from "@lodge-labs/gpu-graph";


interface UseGraphLoaderParams {
  projectId: string | null;
  /** Coordinate space the owning pane reads. ``lnglat`` replaces the browse
   *  window with the geographic viewport window; there is no artifact shape
   *  the two spaces share, so this switches the loader outright rather than
   *  parameterizing it. */
  space: BinaryCoordinateSpace;
  filters: NetworkFilters;
  sizeMetric: SizeMetric;
  colorMode: ColorMode;
  /** Entity property the artifact must be packed with, or ``null`` for the
   *  two colourings every artifact already carries. Part of the artifact's
   *  identity: it changes the bytes the server returns, so it participates in
   *  the request, in the geographic tile memo, and in the reload below. */
  colorProperty: string | null;
  binaryGraphRef: MutableRefObject<PackedNetworkBinaryGraph | null>;
  nodeCountRef: MutableRefObject<number>;
  loadGenRef: MutableRefObject<number>;
  projectIdRef: MutableRefObject<string | null>;
  filtersRef: MutableRefObject<NetworkFilters>;
  applyVisualProps: (
    nodes: GraphNode[],
    metric: SizeMetric,
    mode: ColorMode,
  ) => GraphNode[];
  clearViewportTileCache: () => void;
  setFilters: Dispatch<SetStateAction<NetworkFilters>>;
  setNodes: Dispatch<SetStateAction<GraphNode[]>>;
  setEdges: Dispatch<SetStateAction<GraphEdge[]>>;
  setBinaryGraph: Dispatch<SetStateAction<PackedNetworkBinaryGraph | null>>;
  setMeta: Dispatch<SetStateAction<GraphMeta | null>>;
  setFilterMeta: Dispatch<SetStateAction<GraphMeta | null>>;
  setHighlightedPath: Dispatch<SetStateAction<string[]>>;
  setPathInfo: Dispatch<SetStateAction<PathInfo | null>>;
  setPathGraph: Dispatch<SetStateAction<GraphResponse | null>>;
  setPathOnly: Dispatch<SetStateAction<boolean>>;
  setLoading: Dispatch<SetStateAction<boolean>>;
  setLoadingFullProjection: Dispatch<SetStateAction<boolean>>;
  setProjectionPreparing: Dispatch<SetStateAction<boolean>>;
  /** A geographic window is in flight for a viewport other than the one
   *  currently drawn. Not the same as ``loading``: panning deliberately
   *  never blanks the map, so the pane keeps the previous window on screen
   *  -- and therefore keeps its NUMBERS on screen, which without this flag
   *  are presented as if they described the viewport being looked at. */
  setGeoWindowPending: Dispatch<SetStateAction<boolean>>;
  setProjectionRecomputing: Dispatch<SetStateAction<boolean>>;
  setError: Dispatch<SetStateAction<string | null>>;
  setFitToken: Dispatch<SetStateAction<number>>;
}

export function useGraphLoader(params: UseGraphLoaderParams) {
  const {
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
  } = params;

  const fullProjectionGenRef = useRef(0);
  const fullProjectionPromiseRef = useRef<Promise<boolean> | null>(null);
  const fullProjectionLoadingRef = useRef(false);
  const loadFullProjectionRef = useRef<(() => Promise<boolean>) | null>(null);
  const projectionRetryTimerRef = useRef<number | null>(null);
  const projectionRetryAttemptRef = useRef(0);
  // First-fetch sentinel so the no-op guard inside ``loadGraph``
  // doesn't skip the initial mount call (when filters happen to
  // already equal DEFAULT_FILTERS, a same-filter re-call coming from
  // snapshot-replay must NOT fire — but the very first call must).
  const hasLoadedOnceRef = useRef(false);
  // Whether this project ships whole. True until a whole-world geographic
  // artifact comes back truncated by the node budget; only then does the pane
  // fall back to viewport windows, which exist for the projects that cannot
  // ship whole. Reset with the other geographic memo whenever the project or
  // the space changes.
  const geoWholeProjectRef = useRef(true);
  const clearProjectionRetry = useCallback((resetAttempts = true) => {
    if (resetAttempts) projectionRetryAttemptRef.current = 0;
    if (projectionRetryTimerRef.current === null) return;
    window.clearTimeout(projectionRetryTimerRef.current);
    projectionRetryTimerRef.current = null;
  }, []);

  const resetGraphLayer = useCallback(() => {
    fullProjectionGenRef.current += 1;
    fullProjectionPromiseRef.current = null;
    fullProjectionLoadingRef.current = false;
    setLoadingFullProjection(false);
    clearProjectionRetry();
    setFilterMeta(null);
    binaryGraphRef.current = null;
    setBinaryGraph(null);
    setNodes([]);
    setEdges([]);
    setMeta(null);
  }, [clearProjectionRetry, setLoadingFullProjection, setFilterMeta, binaryGraphRef,
    setBinaryGraph, setNodes, setEdges, setMeta]);

  useEffect(() => {
    return () => clearProjectionRetry();
  }, [clearProjectionRetry]);

  useEffect(() => {
    clearProjectionRetry();
    setProjectionPreparing(false);
    geoWholeProjectRef.current = true;
  }, [clearProjectionRetry, projectId, setProjectionPreparing]);

  const upgradeOverview = useOverviewUpgrade({
    projectId, colorProperty, binaryGraphRef, loadGenRef, setBinaryGraph, setMeta, setFilterMeta, setError,
  });

  const loadGraph = useCallback(
    async (overrides?: Partial<NetworkFilters>, opts?: { force?: boolean }) => {
      if (!projectId) return;
      if (
        !opts?.force &&
        fullProjectionLoadingRef.current &&
        isWindowOnlyPatch(overrides)
      ) {
        return;
      }
      const f = clampNetworkFilters({ ...filters, ...overrides });
      if (
        !opts?.force &&
        canUseBinaryBrowseWindow(f) &&
        isBinaryClientSidePatch(overrides) &&
        binaryGraphSatisfiesWindow(binaryGraphRef.current, f)
      ) {
        if (overrides || !filtersEqual(f, filters)) setFilters(f);
        setProjectionPreparing(false);
        setError(null);
        return;
      }
      if (
        !opts?.force &&
        isWindowOnlyPatch(overrides) &&
        binaryGraphSatisfiesWindow(binaryGraphRef.current, f)
      ) {
        return;
      }
      // Snapshot-replay (arrow-back, polling round-trip from parent)
      // calls loadGraph with the same filters that are already loaded.
      // Skip it — otherwise the canvas re-mounts with a fresh node
      // array and the layout flickers for a second on every click.
      // ``force`` bypasses this so clearing a path view re-fetches the
      // browse window even though the filters are unchanged.
      if (!opts?.force && hasLoadedOnceRef.current && filtersEqual(f, filters))
        return;
      // Flip the sentinel BEFORE awaiting so a flood of concurrent
      // calls (mount + pending-command flush + arrow-replay can all
      // arrive in the same tick) early-returns once the first call
      // has committed to fetch — without this, every concurrent call
      // sees the ref as false and fires its own network request.
      hasLoadedOnceRef.current = true;
      const gen = ++loadGenRef.current;
      if ((f.layer ?? "world") !== (filters.layer ?? "world")) {
        resetGraphLayer();
      }
      clearViewportTileCache();
      setLoading(true);
      setError(null);

      // Update filters immediately so the filter panel reflects the
      // change before the API responds (optimistic update).
      if (overrides || !filtersEqual(f, filters)) setFilters(f);

      try {
        if (canUseBinaryBrowseWindow(f)) {
          const useOverview = shouldUseOverviewFirstPaint(
            overrides,
            binaryGraphRef.current,
          );
          const params = useOverview
            ? buildBinaryOverviewGraphParams(projectId, f)
            : buildBinaryGraphParams(projectId, f, colorProperty);
          const binaryResponse = await apiFetchCachedArrayBufferResult(
            `/network/graph/binary?${params}`,
          );
          if (gen !== loadGenRef.current) return;
          if (
            !opts?.force &&
            isWindowOnlyPatch(overrides) &&
            binaryGraphSatisfiesWindow(binaryGraphRef.current, f)
          ) {
            return;
          }
          const data = applyBinaryProjectionHeaders(
            parseNetworkBinaryGraphPacked(binaryResponse.buffer),
            binaryResponse.headers,
          );
          const isStaleWindow = data.meta.graph_projection?.status !== "fresh";
          binaryGraphRef.current = data;
          setBinaryGraph(data);
          setNodes([]);
          setEdges([]);
          setMeta(data.meta);
          setFilterMeta((prev) => mergeFilterMeta(prev, data.meta));
          setProjectionPreparing(isStaleWindow);
          clearProjectionRetry(!isStaleWindow);
          if (isStaleWindow) {
            const requestedProjectId = projectId;
            const retryDelayMs = projectionRetryDelayMs(
              projectionRetryAttemptRef.current,
            );
            projectionRetryAttemptRef.current += 1;
            projectionRetryTimerRef.current = window.setTimeout(() => {
              projectionRetryTimerRef.current = null;
              if (projectIdRef.current === requestedProjectId && gen === loadGenRef.current) {
                void loadGraph(overrides, { ...opts, force: true });
              }
            }, retryDelayMs);
          }
          setFitToken((t) => t + 1);
          setHighlightedPath([]);
          setPathInfo(null);
          setPathGraph(null);
          setPathOnly(false);
          // An overview needs ids and names; a window packed without names needs names.
          if ((useOverview && !data.interactionReady) || data.hasNodeLabels === false) {
            upgradeOverview(data, f, gen);
          }
          return;
        }
        const data = await fetchGraphResponse(projectId, f);
        if (gen !== loadGenRef.current) return;
        if (
          !opts?.force &&
          isWindowOnlyPatch(overrides) &&
          binaryGraphSatisfiesWindow(binaryGraphRef.current, f)
        ) {
          return;
        }
        const styled = applyVisualProps(data.nodes, sizeMetric, colorMode);
        binaryGraphRef.current = null;
        setBinaryGraph(null);
        setNodes(styled);
        setEdges(data.edges);
        setMeta(data.meta);
        setFilterMeta((prev) => mergeFilterMeta(prev, data.meta));
        setProjectionPreparing(false);
        clearProjectionRetry();
        // A real reload fits the camera (unlike viewport streaming).
        setFitToken((t) => t + 1);
        // Browsing exits any active shortest-path view.
        setHighlightedPath([]);
        setPathInfo(null);
        setPathGraph(null);
        setPathOnly(false);
      } catch (err) {
        if (gen !== loadGenRef.current) return;
        const preparingMeta = preparingProjectionMeta(err);
        if (preparingMeta) {
          const hasVisibleGraph =
            (binaryGraphRef.current?.nodeCount ?? 0) > 0 ||
            nodeCountRef.current > 0;
          if (!hasVisibleGraph) {
            binaryGraphRef.current = null;
            setBinaryGraph(null);
            setNodes([]);
            setEdges([]);
          }
          setMeta((prev) =>
            prev
              ? { ...prev, graph_projection: preparingMeta.graph_projection }
              : preparingMeta,
          );
          setFilterMeta((prev) => mergeFilterMeta(prev, preparingMeta));
          setProjectionPreparing(true);
          setError(null);
          clearProjectionRetry(false);
          if (preparingMeta.graph_projection?.execution?.status === "dead_letter") {
            setError(preparingMeta.graph_projection.execution.last_error ?? null);
            return;
          }
          const requestedProjectId = projectId;
          const retryDelayMs = projectionRetryDelayMs(
            projectionRetryAttemptRef.current,
          );
          projectionRetryAttemptRef.current += 1;
          projectionRetryTimerRef.current = window.setTimeout(() => {
            projectionRetryTimerRef.current = null;
            if (projectIdRef.current === requestedProjectId && gen === loadGenRef.current) {
              void loadGraph(overrides, { ...opts, force: true });
            }
          }, retryDelayMs);
          return;
        }
        setError(err instanceof Error ? err.message : defineSourceText("Failed to load graph"));
        // Revert optimistic filter update on error. The has-loaded
        // sentinel stays flipped — filters were rolled back, so any
        // user retry resolves to a different ``f`` and bypasses the
        // no-op guard naturally.
        if (overrides) setFilters(filters);
      } finally {
        if (gen === loadGenRef.current) setLoading(false);
      }
    },
    [
      upgradeOverview,
      projectId,
      filters,
      sizeMetric,
      colorMode,
      colorProperty,
      applyVisualProps,
      clearProjectionRetry,
      clearViewportTileCache,
      resetGraphLayer,
      binaryGraphRef,
      setFilters,
      setProjectionPreparing,
      setError,
      loadGenRef,
      setLoading,
      setBinaryGraph,
      setNodes,
      setEdges,
      setMeta,
      setFilterMeta,
      projectIdRef,
      setFitToken,
      setHighlightedPath,
      setPathInfo,
      setPathGraph,
      setPathOnly,
      nodeCountRef,
    ],
  );

  const loadFullProjection = useCallback(async (): Promise<boolean> => {
    if (!projectId) return false;
    if (fullProjectionPromiseRef.current) {
      return fullProjectionPromiseRef.current;
    }
    const promise = (async (): Promise<boolean> => {
      const fullProjectionGen = ++fullProjectionGenRef.current;
      const requestedProjectId = projectId;
      const hasVisibleGraph =
        (binaryGraphRef.current?.nodeCount ?? 0) > 0 ||
        nodeCountRef.current > 0;
      fullProjectionLoadingRef.current = true;
      setLoadingFullProjection(true);
      setLoading(!hasVisibleGraph);
      setError(null);
      try {
        const binaryParams = buildBinaryGraphParams(
          projectId,
          filtersRef.current,
          colorProperty,
        );
        const binaryResponse = await apiFetchCachedArrayBufferResult(
          `/network/graph/binary?${binaryParams}`,
        );
        if (
          fullProjectionGen !== fullProjectionGenRef.current ||
          projectIdRef.current !== requestedProjectId
        ) {
          return false;
        }
        const data = applyBinaryProjectionHeaders(
          parseNetworkBinaryGraphPacked(binaryResponse.buffer),
          binaryResponse.headers,
        );
        const isStaleWindow = data.meta.graph_projection?.status !== "fresh";
        loadGenRef.current += 1;
        clearViewportTileCache();
        binaryGraphRef.current = data;
        setBinaryGraph(data);
        if (data.hasNodeLabels === false) upgradeOverview(data, filtersRef.current, loadGenRef.current);
        setNodes([]);
        setEdges([]);
        setMeta(data.meta);
        setFilterMeta((prev) => mergeFilterMeta(prev, data.meta));
        setProjectionPreparing(isStaleWindow);
        if (isStaleWindow) {
          clearProjectionRetry(false);
          const retryDelayMs = projectionRetryDelayMs(
            projectionRetryAttemptRef.current,
          );
          projectionRetryAttemptRef.current += 1;
          projectionRetryTimerRef.current = window.setTimeout(() => {
            projectionRetryTimerRef.current = null;
            if (projectIdRef.current === requestedProjectId && fullProjectionGen === fullProjectionGenRef.current) {
              void loadFullProjection();
            }
          }, retryDelayMs);
        } else {
          projectionRetryAttemptRef.current = 0;
          clearProjectionRetry();
        }
        // Loading the full projection swaps in the whole node set, whose
        // extent differs from any window/overview shown before it. Always
        // fit -- gating on ``!hasVisibleGraph`` left the camera framed on the
        // old (smaller) window while the full graph rendered off-screen.
        setFitToken((t) => t + 1);
        setHighlightedPath([]);
        setPathInfo(null);
        setPathGraph(null);
        setPathOnly(false);
        hasLoadedOnceRef.current = true;
        return true;
      } catch (err) {
        if (
          fullProjectionGen !== fullProjectionGenRef.current ||
          projectIdRef.current !== requestedProjectId
        ) {
          return false;
        }
        const preparingMeta = preparingProjectionMeta(err);
        if (preparingMeta) {
          if (!hasVisibleGraph) {
            loadGenRef.current += 1;
            binaryGraphRef.current = null;
            setBinaryGraph(null);
            setNodes([]);
            setEdges([]);
          }
          setMeta((prev) =>
            prev
              ? { ...prev, graph_projection: preparingMeta.graph_projection }
              : preparingMeta,
          );
          setFilterMeta((prev) => mergeFilterMeta(prev, preparingMeta));
          setProjectionPreparing(true);
          setError(null);
          hasLoadedOnceRef.current = true;
          clearProjectionRetry(false);
          if (preparingMeta.graph_projection?.execution?.status === "dead_letter") {
            setError(preparingMeta.graph_projection.execution.last_error ?? null);
            return false;
          }
          const retryDelayMs = projectionRetryDelayMs(
            projectionRetryAttemptRef.current,
          );
          projectionRetryAttemptRef.current += 1;
          projectionRetryTimerRef.current = window.setTimeout(() => {
            projectionRetryTimerRef.current = null;
            if (projectIdRef.current === requestedProjectId && fullProjectionGen === fullProjectionGenRef.current) {
              void loadFullProjection();
            }
          }, retryDelayMs);
          return false;
        }
        setProjectionPreparing(false);
        clearProjectionRetry();
        setError(
          err instanceof Error ? err.message : defineSourceText("Failed to load full projection"),
        );
        return false;
      } finally {
        if (fullProjectionGen === fullProjectionGenRef.current) {
          setLoadingFullProjection(false);
          fullProjectionLoadingRef.current = false;
        }
        if (projectIdRef.current === requestedProjectId) setLoading(false);
      }
    })();
    fullProjectionPromiseRef.current = promise;
    try {
      return await promise;
    } finally {
      if (fullProjectionPromiseRef.current === promise) {
        fullProjectionPromiseRef.current = null;
      }
    }
  }, [
    upgradeOverview,
    clearProjectionRetry,
    clearViewportTileCache,
    colorProperty,
    projectId,
    binaryGraphRef,
    nodeCountRef,
    setLoadingFullProjection,
    setLoading,
    setError,
    filtersRef,
    projectIdRef,
    loadGenRef,
    setBinaryGraph,
    setNodes,
    setEdges,
    setMeta,
    setFilterMeta,
    setProjectionPreparing,
    setFitToken,
    setHighlightedPath,
    setPathInfo,
    setPathGraph,
    setPathOnly,
  ]);
  loadFullProjectionRef.current = loadFullProjection;

  // -----------------------------------------------------------------------
  // Geographic space.
  //
  // A geographic pane has no browse window: the only artifact that exists is
  // the viewport the camera is showing. Viewports are quantized onto the
  // shared tile grid (in its ``lnglat`` mode) so a pan that stays inside a
  // tile reuses the artifact the server already cached, and a quantized tile
  // lands exactly on the server's own bbox cache key.

  const geoBoundsRef = useRef<ViewportBounds | null>(null);
  const geoTileKeyRef = useRef<string | null>(null);
  const geoPending = useRef<{ key: string; controller: AbortController } | null>(null);
  useEffect(() => () => {
    geoPending.current?.controller.abort();
    geoPending.current = null;
  }, [projectId]);
  // What is actually DRAWN, as distinct from geoTileKeyRef, which doubles as
  // the "already answered, do not refetch" memo and is deliberately nulled by
  // scheduleRetry and by an explicit reload. Only this can answer the question
  // the pending flag asks: is the artifact on screen for a different camera
  // than the one being fetched?
  const geoServedTileKeyRef = useRef<string | null>(null);
  const runGeoWindowRef = useRef<
    ((bounds: ViewportBounds, f: NetworkFilters) => Promise<void>) | null
  >(null);

  const runGeoWindow = useCallback(
    async (bounds: ViewportBounds, f: NetworkFilters) => {
      const requestedProjectId = projectIdRef.current;
      if (!requestedProjectId) return;
      geoBoundsRef.current = bounds;
      // The whole project, once. One world-box artifact is one cache key, so a
      // pan or a zoom never asks the server for anything and the map only
      // redraws when the data behind it changes. Viewport windows exist for
      // the projects that cannot ship whole; the pane switches to them only
      // after a whole-world artifact comes back truncated by the node budget.
      const requestBounds = geoWholeProjectRef.current ? GEO_WORLD_BOUNDS : bounds;
      const tile = quantizeViewportTile(requestBounds, "lnglat");
      // The colour property joins the tile key because it changes the bytes,
      // not the box. Without it, switching properties over ground the pane has
      // already covered would be answered from the memo with the artifact
      // coloured by the previous one.
      const tileKey = `${viewportTileKey(requestedProjectId, f, tile, "lnglat")}|${colorProperty ?? ""}`;
      if (geoPending.current?.key === tileKey && !geoPending.current.controller.signal.aborted) return;
      // A superseded download can hold up the new layer for seconds. Cancel
      // only this pane's request, even when returning to the displayed tile.
      geoPending.current?.controller.abort();
      if (geoTileKeyRef.current === tileKey) return;
      const controller = new AbortController();
      geoPending.current = { key: tileKey, controller };
      const gen = ++loadGenRef.current;
      // Panning must never blank the map, so only a pane with nothing drawn
      // yet shows the spinner.
      if (binaryGraphRef.current === null) setLoading(true);
      // A pane that IS showing something keeps showing it, which is right --
      // but what it shows is the previous viewport's artifact and the previous
      // viewport's counts. Without this the readout says "showing all N in
      // view" about a viewport the operator left seconds ago.
      //
      // Only when the drawn artifact is for a DIFFERENT tile. A projection
      // retry re-requests the same viewport it is already displaying
      // correctly, and calling that "loading this view" would replace an
      // accurate readout with a vague one for the whole backoff.
      else
        setGeoWindowPending(
          geoWindowPendingFor(geoServedTileKeyRef.current, tileKey),
        );
      setError(null);
      const scheduleRetry = () => {
        clearProjectionRetry(false);
        const retryDelayMs = projectionRetryDelayMs(
          projectionRetryAttemptRef.current,
        );
        projectionRetryAttemptRef.current += 1;
        projectionRetryTimerRef.current = window.setTimeout(() => {
          projectionRetryTimerRef.current = null;
          if (projectIdRef.current !== requestedProjectId || gen !== loadGenRef.current) return;
          // The retry asks for the same viewport, so the served-tile memo has
          // to be dropped or the retry would be answered from it.
          geoTileKeyRef.current = null;
          void runGeoWindowRef.current?.(bounds, f);
        }, retryDelayMs);
      };
      try {
        const params = buildGeoBinaryGraphParams(
          requestedProjectId,
          f,
          tile,
          colorProperty,
        );
        const binaryResponse = await apiFetchCachedArrayBufferResult(
          `/network/graph/binary?${params}`,
          { signal: controller.signal },
        );
        if (controller.signal.aborted || gen !== loadGenRef.current) return;
        const data = applyBinaryProjectionHeaders(
          parseNetworkBinaryGraphPacked(binaryResponse.buffer),
          binaryResponse.headers,
        );
        if (data.coordinateSpace !== "lnglat") {
          // The canvas refuses to draw a projection-space artifact too, but
          // keeping it out of the pane's state means a stale geographic
          // artifact stays on screen instead of being replaced by layout
          // coordinates that only the canvas would recognise as wrong.
          setError(
            defineSourceText("The server answered a geographic request with a relational artifact, so nothing was drawn."),
          );
          return;
        }
        if (
          geoWholeProjectRef.current &&
          data.meta.graph_window?.has_more_nodes === true
        ) {
          // Too many placed entities to ship whole. Nothing of this artifact
          // is drawn: from here on the pane asks for the camera's box,
          // starting with the one it is looking at.
          geoWholeProjectRef.current = false;
          void runGeoWindowRef.current?.(bounds, f);
          return;
        }
        geoTileKeyRef.current = tileKey;
        geoServedTileKeyRef.current = tileKey;
        binaryGraphRef.current = data;
        setBinaryGraph(data);
        setNodes([]);
        setEdges([]);
        setMeta(data.meta);
        setFilterMeta((prev) => mergeFilterMeta(prev, data.meta));
        const isStaleWindow = data.meta.graph_projection?.status !== "fresh";
        setProjectionPreparing(isStaleWindow);
        clearProjectionRetry(!isStaleWindow);
        if (isStaleWindow) scheduleRetry();
        // Browsing a map exits any active shortest-path view, exactly as a
        // relational reload does.
        setHighlightedPath([]);
        setPathInfo(null);
        setPathGraph(null);
        setPathOnly(false);
      } catch (err) {
        if (controller.signal.aborted || gen !== loadGenRef.current) return;
        const preparingMeta = preparingProjectionMeta(err);
        if (preparingMeta) {
          if ((binaryGraphRef.current?.nodeCount ?? 0) === 0) {
            binaryGraphRef.current = null;
            setBinaryGraph(null);
          }
          setMeta((prev) =>
            prev
              ? { ...prev, graph_projection: preparingMeta.graph_projection }
              : preparingMeta,
          );
          setFilterMeta((prev) => mergeFilterMeta(prev, preparingMeta));
          setProjectionPreparing(true);
          setError(null);
          // A failed or cancelled build is a terminal row: the server dedupes
          // every re-read onto it and never rebuilds, so polling would only
          // hit the database every 3 seconds forever. The pane shows the
          // reason and the retry action; ``retryGeoArtifactBuild`` restarts
          // the loop once the row is requeued.
          const buildStatus =
            preparingMeta.graph_projection?.artifact_request?.status;
          if (buildStatus !== "failed" && buildStatus !== "cancelled") {
            scheduleRetry();
          }
          return;
        }
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to load the geographic window"),
        );
      } finally {
        // A → B → A can leave two requests with the same key settling.
        if (geoPending.current?.controller === controller) {
          geoPending.current = null;
          setGeoWindowPending(false);
        }
        if (gen === loadGenRef.current) setLoading(false);
      }
    },
    [
      binaryGraphRef,
      clearProjectionRetry,
      colorProperty,
      loadGenRef,
      projectIdRef,
      setGeoWindowPending,
      setBinaryGraph,
      setEdges,
      setError,
      setFilterMeta,
      setHighlightedPath,
      setLoading,
      setMeta,
      setNodes,
      setPathGraph,
      setPathInfo,
      setPathOnly,
      setProjectionPreparing,
    ],
  );
  // Synced in an effect rather than during render: the only reader is the
  // retry timer, which fires long after the commit.
  useEffect(() => {
    runGeoWindowRef.current = runGeoWindow;
  }, [runGeoWindow]);

  /** Load the geographic window for ``bounds``. Omitting them re-requests the
   *  last viewport the camera reported, and before any camera has moved that
   *  is the whole world — a geographic pane never opens with no window. */
  const loadGeoWindow = useCallback(
    async (bounds?: ViewportBounds | null) => {
      await runGeoWindow(
        bounds ?? geoBoundsRef.current ?? GEO_WORLD_VIEWPORT,
        clampNetworkFilters(filtersRef.current),
      );
    },
    [filtersRef, runGeoWindow],
  );

  // ``loadGraph`` in the geographic space. Same signature, because every
  // caller (the pane's reset, the filter panel, the agent command handle)
  // means "reload this pane" and must not have to know which space it is in.
  const loadGeoGraph = useCallback(
    async (overrides?: Partial<NetworkFilters>) => {
      const f = clampNetworkFilters({ ...filtersRef.current, ...overrides });
      if ((f.layer ?? "world") !== (filtersRef.current.layer ?? "world")) {
        resetGraphLayer();
      }
      if (overrides || !filtersEqual(f, filtersRef.current)) setFilters(f);
      // An explicit reload drops the served-tile memo: the caller is asking
      // for this viewport again, not asking whether it was already answered.
      geoTileKeyRef.current = null;
      await runGeoWindow(geoBoundsRef.current ?? GEO_WORLD_VIEWPORT, f);
    },
    [filtersRef, runGeoWindow, setFilters, resetGraphLayer],
  );

  // There is no full geographic artifact: the packers behind the full,
  // overview and id-map shapes all emit force-layout coordinates, and the
  // server refuses to serve one under a geographic request. A geographic
  // pane's window is its camera, so "load everything" has no meaning here.
  const loadGeoFullProjection = useCallback(async () => false, []);

  const geographic = space === "lnglat";
  const loadGraphForSpace = useMemo<typeof loadGraph>(
    () => (geographic ? (overrides) => loadGeoGraph(overrides) : loadGraph),
    [geographic, loadGeoGraph, loadGraph],
  );
  // Toggling a pane between the two spaces invalidates whatever is loaded:
  // both artifacts carry coordinates in the same fields, so keeping one while
  // the other loads would draw layout positions on a map (or longitudes in a
  // force layout) for as long as the request takes.
  const loadedSpaceRef = useRef(space);
  useEffect(() => {
    if (loadedSpaceRef.current === space) return;
    loadedSpaceRef.current = space;
    loadGenRef.current += 1;
    clearProjectionRetry();
    clearViewportTileCache();
    geoTileKeyRef.current = null;
    geoPending.current?.controller.abort();
    geoPending.current = null;
    geoServedTileKeyRef.current = null;
    geoWholeProjectRef.current = true;
    setGeoWindowPending(false);
    hasLoadedOnceRef.current = false;
    binaryGraphRef.current = null;
    setBinaryGraph(null);
    setNodes([]);
    setEdges([]);
    setMeta(null);
    setProjectionPreparing(false);
    setError(null);
    void loadGraphForSpace();
  }, [
    binaryGraphRef,
    clearProjectionRetry,
    clearViewportTileCache,
    loadGenRef,
    loadGraphForSpace,
    setGeoWindowPending,
    setBinaryGraph,
    setEdges,
    setError,
    setMeta,
    setNodes,
    setProjectionPreparing,
    space,
  ]);

  // Choosing a property is choosing a different artifact, so it reloads.
  // Nothing else can produce the extra array: the one on screen was packed
  // without it, and re-colouring from what is already in the browser would
  // draw a property the client does not have.
  const loadedColorPropertyRef = useRef(colorProperty);
  useEffect(() => {
    if (loadedColorPropertyRef.current === colorProperty) return;
    loadedColorPropertyRef.current = colorProperty;
    if (geographic) {
      // ``loadGeoGraph`` drops the served-tile memo, which is what makes the
      // current viewport re-request rather than resolve from the tile the
      // previous property was served under.
      void loadGeoGraph();
      return;
    }
    // ``force`` is required: the window guards would otherwise see a graph
    // that already satisfies the node budget and skip the fetch.
    void loadGraph(undefined, { force: true });
  }, [colorProperty, geographic, loadGeoGraph, loadGraph]);

  const recomputeProjection = useCallback(async () => {
    if (!projectId) return;
    setProjectionRecomputing(true);
    setError(null);
    try {
      const data = await apiFetch<GraphProjectionRecomputeResponse>(
        `/network/graph/projection/recompute?${new URLSearchParams({ project_id: projectId, layer: filtersRef.current.layer ?? "world" })}`,
        { method: "POST" },
      );
      setMeta((prev) =>
        prev ? { ...prev, graph_projection: data.graph_projection } : prev,
      );
      void loadGraph(undefined, { force: true });
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to recompute graph projection"),
      );
    } finally {
      setProjectionRecomputing(false);
    }
  }, [projectId, filtersRef, setProjectionRecomputing, setError, setMeta, loadGraph]);

  // Only an explicit retry requeues a terminal build row; polling stopped when
  // it failed, so re-asking for the viewport here is what restarts the loop.
  const retryGeoArtifactBuild = useCallback(
    async (requestId: string) => {
      setError(null);
      try {
        await apiFetch(
          `/network/graph/binary/artifact-requests/${encodeURIComponent(requestId)}/retry`,
          { method: "POST" },
        );
      } catch (err) {
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to retry the map build"),
        );
        return;
      }
      await loadGeoGraph();
    },
    [loadGeoGraph, setError],
  );

  return {
    loadGraph: loadGraphForSpace,
    loadFullProjection: geographic ? loadGeoFullProjection : loadFullProjection,
    loadGeoWindow,
    recomputeProjection,
    retryGeoArtifactBuild,
  };
}
