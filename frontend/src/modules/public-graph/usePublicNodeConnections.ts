import { defineSourceText } from "@/lib/i18n";
import { useEffect, useState } from "react";
import { readPublicGraph } from "./publicGraphRead";
import type {
  GraphNode,
  GraphResponse,
} from "@/modules/network-analysis/types";

export interface PublicNodeConnection {
  node: GraphNode;
  relationshipType: string;
  direction: "incoming" | "outgoing";
}

export function connectionsFromGraph(
  graph: GraphResponse,
  selectedNodeId: string,
): PublicNodeConnection[] {
  const nodesById = new Map(graph.nodes.map((node) => [node.id, node]));
  const seen = new Set<string>();
  const connections: PublicNodeConnection[] = [];
  for (const edge of graph.edges) {
    const outgoing = edge.source === selectedNodeId;
    const neighborId = outgoing ? edge.target : edge.source;
    if (!outgoing && edge.target !== selectedNodeId) continue;
    const node = nodesById.get(neighborId);
    const key = `${neighborId}:${edge.relationship_type}:${outgoing}`;
    if (!node || seen.has(key)) continue;
    seen.add(key);
    connections.push({
      node,
      relationshipType: edge.relationship_type,
      direction: outgoing ? "outgoing" : "incoming",
    });
  }
  return connections.sort(
    (left, right) =>
      right.node.metrics.degree - left.node.metrics.degree ||
      left.node.label.localeCompare(right.node.label),
  );
}

interface ConnectionState {
  nodeId: string | null;
  connections: PublicNodeConnection[];
  loading: boolean;
  error: string | null;
  hasMore: boolean;
}

const EMPTY_STATE: ConnectionState = {
  nodeId: null,
  connections: [],
  loading: false,
  error: null,
  hasMore: false,
};

export function usePublicNodeConnections(
  token: string,
  selectedNodeId: string | null,
): ConnectionState {
  const [state, setState] = useState<ConnectionState>(EMPTY_STATE);

  useEffect(() => {
    if (!selectedNodeId) {
      return;
    }
    const controller = new AbortController();
    const params = new URLSearchParams({
      center: selectedNodeId,
      hops: "1",
      max_nodes: "500",
      max_edges: "2000",
    });
    void readPublicGraph(token, params, controller.signal)
      .then((graph) => {
        const connections = connectionsFromGraph(graph, selectedNodeId);
        setState({
          nodeId: selectedNodeId,
          connections,
          loading: false,
          error: null,
          hasMore:
            Boolean(graph.meta.graph_window?.has_more_nodes) ||
            Boolean(graph.meta.graph_window?.has_more_edges),
        });
      })
      .catch((cause: unknown) => {
        if (cause instanceof Error && cause.name === "AbortError") return;
        setState({
          ...EMPTY_STATE,
          nodeId: selectedNodeId,
          error:
            cause instanceof Error
              ? cause.message
              : defineSourceText("Connections are unavailable."),
        });
      });
    return () => controller.abort();
  }, [selectedNodeId, token]);

  if (!selectedNodeId) return EMPTY_STATE;
  if (state.nodeId !== selectedNodeId) {
    return { ...EMPTY_STATE, nodeId: selectedNodeId, loading: true };
  }
  return state;
}
