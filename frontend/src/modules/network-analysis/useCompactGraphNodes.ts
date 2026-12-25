import { useCallback, useMemo, useRef } from "react";
import type { FocusTunnelMode } from "./compact-ontology-pane-types";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import type { GraphEdge, GraphNode } from "./types";

const emptyNeighborSet = new Set<string>();

interface UseCompactGraphNodesParams {
  nodes: GraphNode[];
  edges: GraphEdge[];
  binaryGraph?: PackedNetworkBinaryGraph | null;
  selectedGroupNodeIds: string[];
  selectedNodeId: string | null;
  fullProjectionLoaded: boolean;
  graphNodeCount: number;
  focusTunnelMode: FocusTunnelMode;
  highlightedPath: string[];
  hiddenNodes: Set<string>;
  showIsolatedNodes: boolean;
  alwaysVisibleNodeIds?: ReadonlySet<string>;
}

export function useCompactGraphNodes(params: UseCompactGraphNodesParams) {
  const {
    nodes,
    edges,
    binaryGraph,
    selectedGroupNodeIds,
    selectedNodeId,
    fullProjectionLoaded,
    graphNodeCount,
    focusTunnelMode,
    highlightedPath,
    hiddenNodes,
    showIsolatedNodes,
    alwaysVisibleNodeIds = emptyNeighborSet,
  } = params;

  const renderedNodeIds = useMemo(() => {
    if (fullProjectionLoaded && graphNodeCount > 100_000) return null;
    // The binary render path sets `nodes` to [] and keeps everything in the
    // packed graph, so deriving this from `nodes` alone reported an EMPTY
    // set whenever a packed graph was loaded. Every node then looked
    // "not rendered", which made selecting one (e.g. from search) trigger a
    // focus-window refetch and collapse the view to that node's
    // neighbourhood.
    if (binaryGraph) {
      const ids = new Set<string>();
      for (let index = 0; index < binaryGraph.nodeCount; index += 1) {
        ids.add(binaryGraph.nodeIdAt(index));
      }
      return ids;
    }
    return new Set(nodes.map((node) => node.id));
  }, [binaryGraph, fullProjectionLoaded, graphNodeCount, nodes]);
  const isRenderedNodeId = useCallback(
    (id: string) => renderedNodeIds === null || renderedNodeIds.has(id),
    [renderedNodeIds],
  );
  const actionNodeIds = useMemo(
    () =>
      selectedGroupNodeIds.length > 0
        ? selectedGroupNodeIds
        : selectedNodeId
          ? [selectedNodeId]
          : [],
    [selectedGroupNodeIds, selectedNodeId],
  );
  const actionNodeSet = useMemo(() => new Set(actionNodeIds), [actionNodeIds]);
  const hasActionTarget = actionNodeIds.length > 0;
  const nodeLookupRef = useRef<{
    nodes: GraphNode[];
    lookup: Map<string, GraphNode>;
  } | null>(null);
  const getNodeById = useCallback(
    (nodeId: string) => {
      let cached = nodeLookupRef.current;
      if (!cached || cached.nodes !== nodes) {
        const lookup = new Map<string, GraphNode>();
        for (const node of nodes) lookup.set(node.id, node);
        cached = { nodes, lookup };
        nodeLookupRef.current = cached;
      }
      const node = cached.lookup.get(nodeId);
      if (node || !binaryGraph?.interactionReady) return node;
      const index = binaryGraph.nodeIndexOf(nodeId);
      if (index === undefined) return undefined;
      return {
        id: nodeId,
        label: binaryGraph.nodeLabelAt(index),
        entity_type: binaryGraph.entityTypeAt(index),
        mention_count: binaryGraph.arrays.nodeMentionCount[index] ?? 0,
        source_document_count:
          binaryGraph.arrays.nodeSourceDocumentCount[index] ?? 0,
        metrics: {
          degree: binaryGraph.arrays.nodeDegree[index] ?? 0,
          pagerank: binaryGraph.arrays.nodePagerank[index] ?? 0,
          betweenness: binaryGraph.arrays.nodeBetweenness[index] ?? 0,
          community: binaryGraph.arrays.nodeCommunity[index] ?? 0,
        },
        x: binaryGraph.arrays.nodeX[index] ?? 0,
        y: binaryGraph.arrays.nodeY[index] ?? 0,
        lod_rank: binaryGraph.arrays.nodeLodRank[index] ?? index,
      };
    },
    [binaryGraph, nodes],
  );
  const adjacencyRef = useRef<{
    binaryGraph: typeof binaryGraph;
    edges: GraphEdge[];
    lookup: Map<string, Set<string>>;
  } | null>(null);
  const getNeighbors = useCallback(
    (nodeId: string) => {
      let cached = adjacencyRef.current;
      if (
        !cached ||
        cached.binaryGraph !== binaryGraph ||
        cached.edges !== edges
      ) {
        const lookup = new Map<string, Set<string>>();
        const ensure = (id: string) => {
          let neighbors = lookup.get(id);
          if (!neighbors) {
            neighbors = new Set<string>();
            lookup.set(id, neighbors);
          }
          return neighbors;
        };
        if (binaryGraph?.interactionReady) {
          const { edgeSourceIndex, edgeTargetIndex } = binaryGraph.arrays;
          for (let index = 0; index < binaryGraph.edgeCount; index += 1) {
            const sourceIndex = edgeSourceIndex[index] ?? -1;
            const targetIndex = edgeTargetIndex[index] ?? -1;
            if (sourceIndex < 0 || targetIndex < 0) continue;
            const sourceId = binaryGraph.nodeIdAt(sourceIndex);
            const targetId = binaryGraph.nodeIdAt(targetIndex);
            if (!sourceId || !targetId) continue;
            ensure(sourceId).add(targetId);
            ensure(targetId).add(sourceId);
          }
        }
        for (const edge of edges) {
          const sourceId =
            typeof edge.source === "object" && edge.source !== null
              ? String((edge.source as { id?: unknown }).id ?? "")
              : String(edge.source ?? "");
          const targetId =
            typeof edge.target === "object" && edge.target !== null
              ? String((edge.target as { id?: unknown }).id ?? "")
              : String(edge.target ?? "");
          if (!sourceId || !targetId) continue;
          ensure(sourceId).add(targetId);
          ensure(targetId).add(sourceId);
        }
        cached = { binaryGraph, edges, lookup };
        adjacencyRef.current = cached;
      }
      return cached.lookup.get(nodeId) ?? emptyNeighborSet;
    },
    [binaryGraph, edges],
  );

  const hiddenNodeIdsExcept = useCallback(
    (visibleNodeIds: ReadonlySet<string>): Set<string> => {
      const hidden = new Set<string>();
      if (binaryGraph?.interactionReady) {
        for (let index = 0; index < binaryGraph.nodeCount; index += 1) {
          const id = binaryGraph.nodeIdAt(index);
          if (!visibleNodeIds.has(id)) hidden.add(id);
        }
        return hidden;
      }
      for (const node of nodes) {
        if (!visibleNodeIds.has(node.id)) hidden.add(node.id);
      }
      return hidden;
    },
    [binaryGraph, nodes],
  );

  const visibleFocusIds = useMemo(() => {
    if (focusTunnelMode === "off" || actionNodeIds.length === 0) {
      return null;
    }
    if (focusTunnelMode === "path") {
      return new Set(
        highlightedPath.length > 0 ? highlightedPath : actionNodeIds,
      );
    }
    const visible = new Set(actionNodeIds);
    for (const id of actionNodeIds) {
      // getNeighbors reads a lazily-built adjacency-map ref as a memoization
      // cache; calling it here during render is the same pattern used
      // throughout this file and was clean before this block was isolated
      // into its own useMemo.
      // eslint-disable-next-line react-hooks/refs
      for (const neighbor of getNeighbors(id)) visible.add(neighbor);
    }
    return visible;
  }, [actionNodeIds, focusTunnelMode, getNeighbors, highlightedPath]);
  const emptyHiddenIds = useMemo(() => new Set<string>(), []);
  const isolatedNodeCount = useMemo(() => {
    if (binaryGraph) {
      let count = 0;
      for (let index = 0; index < binaryGraph.nodeCount; index += 1) {
        if ((binaryGraph.arrays.nodeDegree[index] ?? 0) <= 0) count += 1;
      }
      return count;
    }
    return nodes.reduce(
      (count, node) => count + ((node.metrics?.degree ?? 0) <= 0 ? 1 : 0),
      0,
    );
  }, [binaryGraph, nodes]);
  const isolatedNodeIds = useMemo(() => {
    const isolated = new Set<string>();
    if (showIsolatedNodes) return isolated;
    if (binaryGraph) {
      for (let index = 0; index < binaryGraph.nodeCount; index += 1) {
        if ((binaryGraph.arrays.nodeDegree[index] ?? 0) <= 0) {
          isolated.add(binaryGraph.nodeIdAt(index));
        }
      }
      return isolated;
    }
    for (const node of nodes) {
      if ((node.metrics?.degree ?? 0) <= 0) isolated.add(node.id);
    }
    return isolated;
  }, [binaryGraph, nodes, showIsolatedNodes]);
  const hiddenIds = useMemo(() => {
    if (
      hiddenNodes.size === 0 &&
      !visibleFocusIds &&
      (showIsolatedNodes || isolatedNodeCount === 0)
    ) {
      return emptyHiddenIds;
    }
    const hidden = new Set(hiddenNodes);
    if (!showIsolatedNodes) {
      for (const id of isolatedNodeIds) {
        if (!alwaysVisibleNodeIds.has(id)) hidden.add(id);
      }
    }
    if (visibleFocusIds) {
      for (const id of hiddenNodeIdsExcept(visibleFocusIds)) hidden.add(id);
    }
    return hidden;
  }, [
    alwaysVisibleNodeIds,
    emptyHiddenIds,
    hiddenNodeIdsExcept,
    hiddenNodes,
    isolatedNodeCount,
    isolatedNodeIds,
    showIsolatedNodes,
    visibleFocusIds,
  ]);

  return {
    renderedNodeIds,
    isRenderedNodeId,
    actionNodeIds,
    actionNodeSet,
    hasActionTarget,
    getNodeById,
    getNeighbors,
    hiddenNodeIdsExcept,
    hiddenIds,
    isolatedNodeCount,
  };
}
