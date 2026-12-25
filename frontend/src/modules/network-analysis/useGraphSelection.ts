import { useCallback, useEffect, useRef, useState } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import { apiFetch } from "@/api/client";
import {
  isSupersededRead,
  readEntityDetailStaged,
  settledDetail,
} from "./entityDetailReads";
import {
  buildGraphNodeEntityDetail,
  hydrateGraphNodeEntityDetail,
  summarizeGraphNodeEntityDetail,
} from "./graphNodeDetail";
import { buildBinaryNodeEntityPreview } from "./networkProjectionStatus";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import type {
  EntityDetail,
  GraphEdge,
  GraphNode,
  NetworkFilters,
  SearchResult,
} from "./types";
import { defineSourceText } from "@/lib/i18n";


interface UseGraphSelectionParams {
  projectId: string | null;
  nodesRef: MutableRefObject<GraphNode[]>;
  edgesRef: MutableRefObject<GraphEdge[]>;
  binaryGraphRef: MutableRefObject<PackedNetworkBinaryGraph | null>;
  setError: Dispatch<SetStateAction<string | null>>;
  setHighlightedPath: Dispatch<SetStateAction<string[]>>;
  loadGraph: (
    overrides?: Partial<NetworkFilters>,
    opts?: { force?: boolean },
  ) => Promise<void>;
}

export function useGraphSelection(params: UseGraphSelectionParams) {
  const {
    projectId,
    nodesRef,
    edgesRef,
    binaryGraphRef,
    setError,
    setHighlightedPath,
    loadGraph,
  } = params;

  const [selectedNode, setSelectedNode] = useState<EntityDetail | null>(null);
  const [searchResults, setSearchResults] = useState<SearchResult[]>([]);

  const [selectedNodeLoading, setSelectedNodeLoading] = useState(false);
  // Track the id whose detail we want, NOT a monotonically-increasing
  // counter. The snapshot-replay loop fires ``selectNode(sameId)`` on
  // top of the user's click, and a counter-based latest-wins guard
  // would drop the user's response for being "stale" even though both
  // calls want the same data — leaving the panel stuck in a loading
  // state that never resolves. Keying on the id means same-id repeats
  // both apply (idempotent), and only a switch to a different node
  // drops in-flight stale responses.
  const lastRequestedNodeIdRef = useRef<string | null>(null);
  const selectedNodeDetailCacheRef = useRef<Map<string, EntityDetail>>(
    new Map(),
  );
  const selectedNodeFetchTimerRef = useRef<number | null>(null);
  const selectedNodeFetchAbortRef = useRef<AbortController | null>(null);
  const clearSelectedNodeFetch = useCallback(() => {
    if (selectedNodeFetchTimerRef.current !== null) {
      window.clearTimeout(selectedNodeFetchTimerRef.current);
      selectedNodeFetchTimerRef.current = null;
    }
    selectedNodeFetchAbortRef.current?.abort();
    selectedNodeFetchAbortRef.current = null;
  }, []);

  useEffect(() => {
    return () => clearSelectedNodeFetch();
  }, [clearSelectedNodeFetch]);

  const selectNode = useCallback(
    (nodeId: string) => {
      if (!projectId) return;
      lastRequestedNodeIdRef.current = nodeId;

      const preview =
        buildBinaryNodeEntityPreview(binaryGraphRef.current, nodeId) ??
        buildGraphNodeEntityDetail(nodeId, nodesRef.current, edgesRef.current);
      const cached = selectedNodeDetailCacheRef.current.get(nodeId);
      if (cached) {
        clearSelectedNodeFetch();
        setSelectedNode(hydrateGraphNodeEntityDetail(cached, preview));
        setSelectedNodeLoading(false);
        return;
      }

      setSelectedNodeLoading(true);
      setSelectedNode(
        preview ? { ...preview, detail_status: "preview" } : null,
      );

      clearSelectedNodeFetch();
      selectedNodeFetchTimerRef.current = window.setTimeout(() => {
        selectedNodeFetchTimerRef.current = null;
        const abortController = new AbortController();
        selectedNodeFetchAbortRef.current = abortController;
        let shown: EntityDetail | null = null;
        void readEntityDetailStaged({
          entityId: nodeId,
          projectId,
          // A graph preview already carries the node's degree and rank, and
          // ``hydrateGraphNodeEntityDetail`` lays them over whatever the
          // server says. Asking the server anyway makes this read wait on a
          // network-analysis rebuild (a 202 it polls) for figures that are
          // then discarded.
          includeMetrics: !preview,
          signal: abortController.signal,
          onSummary: (summary) => {
            if (lastRequestedNodeIdRef.current !== nodeId) return;
            shown = summarizeGraphNodeEntityDetail(summary, preview);
            setSelectedNode(shown);
            setSelectedNodeLoading(false);
          },
        })
          .then((detail) => {
            const hydratedDetail = hydrateGraphNodeEntityDetail(detail, preview);
            selectedNodeDetailCacheRef.current.set(nodeId, hydratedDetail);
            if (lastRequestedNodeIdRef.current !== nodeId) return;
            setSelectedNode(hydratedDetail);
          })
          .catch((err: unknown) => {
            if (abortController.signal.aborted) return;
            if (lastRequestedNodeIdRef.current !== nodeId) return;
            // Keep what is already on screen. A shown summary stops waiting
            // for links that will not come; with neither summary nor graph
            // preview there is nothing to show.
            if (shown) {
              setSelectedNode(settledDetail(shown));
            } else if (!preview) {
              setSelectedNode(null);
            }
            if (isSupersededRead(err)) return;
            setError(
              err instanceof Error
                ? err.message
                : defineSourceText("Failed to load entity details"),
            );
          })
          .finally(() => {
            if (selectedNodeFetchAbortRef.current === abortController) {
              selectedNodeFetchAbortRef.current = null;
            }
            if (lastRequestedNodeIdRef.current === nodeId) {
              setSelectedNodeLoading(false);
            }
          });
      }, 80);
    },
    [
      clearSelectedNodeFetch,
      projectId,
      binaryGraphRef,
      nodesRef,
      edgesRef,
      setError,
    ],
  );

  useEffect(() => {
    selectedNodeDetailCacheRef.current.clear();
    clearSelectedNodeFetch();
    lastRequestedNodeIdRef.current = null;
    // Reset loading state on project change; preserved from before the
    // useNetworkData split (the lint rule only surfaces once this effect
    // is isolated from the rest of the hook).
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setSelectedNodeLoading(false);
  }, [clearSelectedNodeFetch, projectId]);

  const clearSelection = useCallback(() => {
    clearSelectedNodeFetch();
    lastRequestedNodeIdRef.current = null;
    setSelectedNode(null);
    setSelectedNodeLoading(false);
    setHighlightedPath([]);
  }, [clearSelectedNodeFetch, setHighlightedPath]);

  const exploreAround = useCallback(
    async (entityId: string) => {
      await loadGraph({ center_entity_ids: [entityId], hops: 1 });
    },
    [loadGraph],
  );

  const searchAbortRef = useRef<AbortController | null>(null);
  const clearAdmissionState = useCallback(() => {
    selectedNodeDetailCacheRef.current.clear();
    searchAbortRef.current?.abort();
    searchAbortRef.current = null;
    setSearchResults([]);
    clearSelection();
  }, [clearSelection]);
  const searchEntities = useCallback(
    async (query: string) => {
      searchAbortRef.current?.abort();
      const trimmed = query.trim();
      if (!projectId || !trimmed) {
        setSearchResults([]);
        return;
      }
      const controller = new AbortController();
      searchAbortRef.current = controller;
      try {
        const data = await apiFetch<{ results: SearchResult[] }>(
          `/network/search?project_id=${projectId}&q=${encodeURIComponent(trimmed)}`,
          { signal: controller.signal },
        );
        if (!controller.signal.aborted) {
          setSearchResults(data.results);
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setSearchResults([]);
        setError(err instanceof Error ? err.message : defineSourceText("Search failed"));
      }
    },
    [projectId, setError],
  );

  return {
    selectedNode,
    selectedNodeLoading,
    searchResults,
    selectNode,
    clearSelection,
    clearAdmissionState,
    exploreAround,
    searchEntities,
  };
}
