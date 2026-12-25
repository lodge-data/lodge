import { useCallback, useState } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import { graphLayerParams } from "./networkGraphParams";
import type { GraphLayer } from "./types";
import { apiFetch } from "@/api/client";
import { expandGraphResponse, graphEdgeKey } from "./networkGraphMerge";
import { buildPathGraph } from "./networkPathGraph";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import type {
  ColorMode,
  GraphEdge,
  GraphMeta,
  GraphNode,
  GraphResponse,
  HighlightNodesCommand,
  HighlightPathCommand,
  IncludeSubgraphCommand,
  PathInfo,
  ShortestPathResponse,
  SizeMetric,
} from "./types";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

interface UseGraphPathHighlightsParams {
  projectId: string | null;
  layer?: GraphLayer;
  loadGenRef: MutableRefObject<number>;
  binaryGraphRef: MutableRefObject<PackedNetworkBinaryGraph | null>;
  nodes: GraphNode[];
  edges: GraphEdge[];
  pathGraph: GraphResponse | null;
  setError: Dispatch<SetStateAction<string | null>>;
  setBinaryGraph: Dispatch<SetStateAction<PackedNetworkBinaryGraph | null>>;
  setNodes: Dispatch<SetStateAction<GraphNode[]>>;
  setEdges: Dispatch<SetStateAction<GraphEdge[]>>;
  setMeta: Dispatch<SetStateAction<GraphMeta | null>>;
  setFitToken: Dispatch<SetStateAction<number>>;
  setHighlightedPath: Dispatch<SetStateAction<string[]>>;
  setPathInfo: Dispatch<SetStateAction<PathInfo | null>>;
  setPathGraph: Dispatch<SetStateAction<GraphResponse | null>>;
  setPathOnly: Dispatch<SetStateAction<boolean>>;
  applyVisualProps: (
    nodes: GraphNode[],
    metric: SizeMetric,
    mode: ColorMode,
  ) => GraphNode[];
  sizeMetric: SizeMetric;
  colorMode: ColorMode;
}

export function useGraphPathHighlights(params: UseGraphPathHighlightsParams) {
  const { t: i18nT } = useI18n();
  const {
    projectId,
    layer,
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
  } = params;

  const [highlightedNodeIds, setHighlightedNodeIds] = useState<string[]>([]);

  // Find the shortest path between two entities and highlight it on the graph
  // the user is already browsing. Do not replace the graph with the API's
  // self-contained path subgraph; that destroys context and makes the command
  // feel like navigation instead of an overlay.
  const findPath = useCallback(
    async (fromId: string, toId: string) => {
      if (!projectId || !fromId || !toId || fromId === toId) {
        return {
          ok: false,
          message: i18nT("Cannot find a path without two distinct entities"),
        };
      }
      const gen = ++loadGenRef.current;
      setError(null);
      try {
        const data = await apiFetch<ShortestPathResponse>(
          `/network/shortest-path?${graphLayerParams(projectId, layer)}` +
            `&from_entity_id=${encodeURIComponent(fromId)}` +
            `&to_entity_id=${encodeURIComponent(toId)}`,
        );
        if (gen !== loadGenRef.current) {
          return { ok: false, message: i18nT("Path request was superseded") };
        }
        if (data.length < 0 || data.path.length === 0) {
          setHighlightedPath([]);
          setPathInfo(null);
          setPathGraph(null);
          setPathOnly(false);
          const from = data.from?.label ?? "those entities";
          const to = data.to?.label;
          const message = defineSourceText("No path between {value0}{value1}.", {
            value0: from,
            value1: to
              ? defineSourceText(" and {target}", { target: to })
              : "",
          });
          setError(message);
          return { ok: false, message };
        }
        setPathGraph(expandGraphResponse(data.graph));
        setHighlightedPath(data.path);
        setPathInfo({
          fromLabel: data.from?.label ?? fromId,
          toLabel: data.to?.label ?? toId,
          length: data.length,
        });
        return {
          ok: true,
          message: defineText("Highlighted path from {value0} to {value1}", {
            value0: data.from?.label ?? fromId,
            value1: data.to?.label ?? toId,
          }),
        };
      } catch (err) {
        if (gen !== loadGenRef.current) {
          return { ok: false, message: i18nT("Path request was superseded") };
        }
        setHighlightedPath([]);
        setPathInfo(null);
        setPathGraph(null);
        setPathOnly(false);
        const message =
          err instanceof Error ? err.message : defineSourceText("Failed to find path");
        setError(message);
        return { ok: false, message };
      }
    },
    [projectId, layer, loadGenRef, setError, i18nT, setPathGraph, setHighlightedPath, setPathInfo, setPathOnly],
  );

  const highlightPath = useCallback(
    (path: HighlightPathCommand, showOnly = false) => {
      const ids = Array.isArray(path.entity_ids)
        ? path.entity_ids.filter(
            (id): id is string => typeof id === "string" && id.length > 0,
          )
        : [];
      if (ids.length < 2) {
        return {
          ok: false,
          message: i18nT("Path highlight requires at least two entity ids"),
        };
      }
      setError(null);
      setHighlightedPath(ids);
      const fromLabel = path.from_label ?? path.nodes?.[0]?.label ?? ids[0];
      const toLabel =
        path.to_label ??
        path.nodes?.[path.nodes.length - 1]?.label ??
        ids[ids.length - 1];
      setPathInfo({
        fromLabel,
        toLabel,
        length: ids.length - 1,
      });
      const suppliedGraph =
        Array.isArray(path.nodes) &&
        path.nodes.length === ids.length &&
        Array.isArray(path.edges)
          ? buildPathGraph(ids, path.nodes, path.edges)
          : null;
      const nextPathGraph = suppliedGraph ?? buildPathGraph(ids, nodes, edges);
      setPathGraph(nextPathGraph);
      setPathOnly(showOnly && nextPathGraph !== null);
      if (showOnly && nextPathGraph === null) {
        return {
          ok: false,
          message: i18nT(
            "Highlighted the path, but path-only view requires every path node and edge",
          ),
        };
      }
      if (showOnly && nextPathGraph !== null) {
        setFitToken((token) => token + 1);
      }
      return {
        ok: true,
        message: showOnly
          ? defineText("Showing only the {value0}-step path", {
              value0: ids.length - 1,
            })
          : defineText("Highlighted {value0}-step path", {
              value0: ids.length - 1,
            }),
      };
    },
    [setError, setHighlightedPath, setPathInfo, nodes, edges, setPathGraph, setPathOnly, i18nT, setFitToken],
  );

  const highlightNodes = useCallback(
    (command: HighlightNodesCommand) => {
      const ids = Array.isArray(command.entity_ids)
        ? command.entity_ids.filter(
            (id): id is string => typeof id === "string" && id.length > 0,
          )
        : [];
      if (ids.length === 0) {
        return {
          ok: false,
          message: i18nT("Node highlight requires at least one entity id"),
        };
      }
      setError(null);
      setHighlightedNodeIds(Array.from(new Set(ids)));
      return {
        ok: true,
        message: defineText("Highlighted {value0} node{value1}", {
          value0: ids.length,
          value1: ids.length === 1 ? "" : "s",
        }),
      };
    },
    [i18nT, setError],
  );

  const includeSubgraph = useCallback(
    (command: IncludeSubgraphCommand) => {
      const incomingNodes = Array.isArray(command.nodes)
        ? command.nodes.filter(
            (node): node is GraphNode =>
              typeof node?.id === "string" &&
              node.id.length > 0 &&
              typeof node.label === "string" &&
              typeof node.entity_type === "string",
          )
        : [];
      if (incomingNodes.length === 0) {
        return {
          ok: false,
          message: i18nT("Subgraph include requires at least one node"),
        };
      }

      const incomingNodeIds = new Set(incomingNodes.map((node) => node.id));
      const incomingEdges = Array.isArray(command.edges)
        ? command.edges.filter(
            (edge): edge is GraphEdge =>
              typeof edge?.source === "string" &&
              typeof edge.target === "string" &&
              edge.source.length > 0 &&
              edge.target.length > 0 &&
              incomingNodeIds.has(edge.source) &&
              incomingNodeIds.has(edge.target),
          )
        : [];

      setError(null);
      binaryGraphRef.current = null;
      setBinaryGraph(null);
      setNodes((prev) => {
        const merged = new Map(prev.map((node) => [node.id, node]));
        for (const node of incomingNodes) {
          merged.set(node.id, { ...merged.get(node.id), ...node });
        }
        return applyVisualProps(
          Array.from(merged.values()),
          sizeMetric,
          colorMode,
        );
      });
      setEdges((prev) => {
        const merged = new Map(prev.map((edge) => [graphEdgeKey(edge), edge]));
        for (const edge of incomingEdges) {
          const id =
            typeof edge.id === "string" && edge.id.length > 0
              ? edge.id
              : graphEdgeKey(edge);
          const normalized = { ...edge, id };
          merged.set(graphEdgeKey(normalized), normalized);
        }
        return Array.from(merged.values());
      });
      setMeta((prev) =>
        prev
          ? {
              ...prev,
              returned_nodes: Math.max(
                prev.returned_nodes,
                nodes.length + incomingNodes.length,
              ),
              returned_edges: Math.max(
                prev.returned_edges,
                edges.length + incomingEdges.length,
              ),
            }
          : prev,
      );

      const ids =
        Array.isArray(command.highlight_entity_ids) &&
        command.highlight_entity_ids.length > 0
          ? command.highlight_entity_ids
          : incomingNodes.map((node) => node.id);
      setHighlightedNodeIds(Array.from(new Set(ids)));
      setFitToken((t) => t + 1);
      return {
        ok: true,
        message: defineText(
          "Included {value0} node{value1} and {value2} edge{value3}",
          {
            value0: incomingNodes.length,
            value1: incomingNodes.length === 1 ? "" : "s",
            value2: incomingEdges.length,
            value3: incomingEdges.length === 1 ? "" : "s",
          },
        ),
      };
    },
    [applyVisualProps, binaryGraphRef, colorMode, edges.length, i18nT, nodes.length, setBinaryGraph, setEdges, setError, setFitToken, setMeta, setNodes, sizeMetric],
  );

  const clearNodeHighlights = useCallback(() => {
    setHighlightedNodeIds([]);
  }, []);

  // Clear the shortest-path overlay without touching the current graph.
  const clearPath = useCallback(() => {
    setPathInfo(null);
    setHighlightedPath([]);
    setPathGraph(null);
    setPathOnly(false);
  }, [setPathInfo, setHighlightedPath, setPathGraph, setPathOnly]);

  const setPathOnlyView = useCallback(
    (enabled: boolean) => {
      setPathOnly(enabled && pathGraph !== null);
      setFitToken((t) => t + 1);
    },
    [pathGraph, setPathOnly, setFitToken],
  );

  return {
    highlightedNodeIds,
    findPath,
    highlightPath,
    highlightNodes,
    includeSubgraph,
    clearNodeHighlights,
    clearPath,
    setPathOnlyView,
  };
}
