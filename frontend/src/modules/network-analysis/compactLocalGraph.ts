import { graphEndpointId } from "./networkPathGraph";
import type { GraphEdge, GraphNode } from "./types";

export const COMPACT_LOCAL_LAYOUT_MAX_NODES = 1_000;

export function shouldUseCompactLocalLayout(
  binaryGraphLoaded: boolean,
  nodeCount: number,
): boolean {
  return (
    !binaryGraphLoaded &&
    nodeCount > 0 &&
    nodeCount <= COMPACT_LOCAL_LAYOUT_MAX_NODES
  );
}

/**
 * Small API windows inherit coordinates from the full projection. Those
 * coordinates preserve global context but make a bounded neighborhood look
 * sparse and disconnected. Remove the inherited simulation state so the force
 * renderer computes a compact layout for just the visible graph.
 */
export function prepareCompactLocalGraph(
  nodes: GraphNode[],
  edges: GraphEdge[],
): { nodes: GraphNode[]; edges: GraphEdge[] } {
  return {
    nodes: nodes.map((node) => {
      const localNode = { ...node };
      delete localNode.x;
      delete localNode.y;
      delete localNode.fx;
      delete localNode.fy;
      return localNode;
    }),
    edges: edges.map((edge) => ({
      ...edge,
      source: graphEndpointId(edge.source),
      target: graphEndpointId(edge.target),
    })),
  };
}
